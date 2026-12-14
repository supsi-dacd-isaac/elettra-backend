import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from contextlib import asynccontextmanager
import pytest
from httpx import AsyncClient, ASGITransport
from datetime import datetime, timezone
from fastapi.testclient import TestClient
import platform
import json
import time
import uuid
import asyncio

# Ensure project root on sys.path so `import main` works when pytest changes CWD
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Mark the process before importing the application.  app.database uses this
# flag to avoid reusing asyncpg connections across the independent event loops
# created by TestClient, pytest-asyncio and AnyIO.
os.environ["ELETTRA_TESTING"] = "1"

# Deployment release pins describe the running image, not the test process.
# Keeping them in the environment makes otherwise isolated unit tests depend on
# the developer's local .env.  Tests for these settings install their own values
# with monkeypatch.
if os.getenv("ELETTRA_TEST_USE_DEPLOYMENT_ENV") != "1":
    for key in (
        "ELETTRA_DEPLOYMENT_ENV",
        "GTFS_ELEVATION_PROFILES_BUCKET",
        "ELEVATION_PROFILES_RELEASE",
        "CONSUMPTION_MODEL_RELEASE",
        "LEGACY_CONSUMPTION_MODEL_RELEASE",
        "VECTO_G2_CONSUMPTION_MODEL_RELEASE",
        "VECTO_G3_CONSUMPTION_MODEL_RELEASE",
        "VECTO_G0_TRANSFER_MODEL_RELEASE",
        "DEFAULT_PREDICTION_STACK",
        "ENABLE_EXPERIMENTAL_PREDICTION_STACKS",
        "ELETTRA_CORE_SOURCE_COMMIT",
        "ELETTRA_CORE_IMAGE_COMMIT",
        "ELETTRA_CORE_IMAGE_TREE_SHA256",
        "ELEVATION_AUX_PROFILE_ALGORITHM",
        "ELEVATION_AUX_ROADS_RELEASE",
    ):
        os.environ.pop(key, None)

# ``DEBUG`` is a common shell variable and Pydantic would otherwise interpret
# it as the application's nested app.debug setting.
os.environ.pop("DEBUG", None)

# Load test environment variables without ever falling back to the deployment
# .env file.

def load_env_file(env_path: Path):
    """Load environment variables from .env file"""
    if env_path.exists():
        with open(env_path, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    # Allow optional leading 'export '
                    if key.startswith('export '):
                        key = key[len('export '):]
                    # Remove quotes if present
                    value = value.strip('"\'')
                    os.environ[key.strip()] = value

# ELETTRA_TEST_ENV_FILE allows CI to provide an explicit file.  Local checkouts
# retain the historical tests/test.env convention.
explicit_test_env = os.getenv("ELETTRA_TEST_ENV_FILE")
env_files = (
    [Path(explicit_test_env).expanduser()]
    if explicit_test_env
    else [PROJECT_ROOT / "tests" / "test.env", PROJECT_ROOT / ".env.test"]
)

for env_file in env_files:
    if env_file.exists():
        load_env_file(env_file)
        break

import main as main_module  # noqa: E402
from main import app  # noqa: E402
from app.core.config import get_cached_settings  # noqa: E402
from app.database import get_async_session  # noqa: E402
from test_support.staging_targets import (  # noqa: E402
    StagingTargetError,
    preflight_local_staging,
    validate_test_targets,
)

settings = get_cached_settings()


@pytest.fixture(autouse=True)
def isolated_auth_request_limits():
    """Unrelated API cases do not share persistent authentication budgets."""
    from app.routers.auth import get_auth_rate_limiter

    absent = object()
    previous = app.dependency_overrides.get(get_auth_rate_limiter, absent)
    limiter = SimpleNamespace(enforce=AsyncMock(return_value=None))
    app.dependency_overrides[get_auth_rate_limiter] = lambda: limiter
    try:
        yield
    finally:
        if previous is absent:
            app.dependency_overrides.pop(get_auth_rate_limiter, None)
        else:
            app.dependency_overrides[get_auth_rate_limiter] = previous


@pytest.fixture(autouse=True)
def isolated_login_failures():
    """General API cases exercise login without sharing failure state.

    Dedicated mini-app tests use the real SQL failure store and guard. Keep
    the actual guard, verifier and credential lookup in unrelated API tests,
    supplying only an explicit fresh failure window for each request here.
    """
    from fastapi import Depends
    from app.database import AsyncSessionLocal
    from app.core.login_protection import LoginProtection
    from app.routers.auth import get_login_protection, get_turnstile_verifier

    @asynccontextmanager
    async def window(*_args, **_kwargs):
        async with AsyncSessionLocal() as session:
            yield SimpleNamespace(
                count=0, session=session,
                record_failure=AsyncMock(return_value=1), clear=AsyncMock(),
            )
            await session.commit()

    def protection(captcha=Depends(get_turnstile_verifier)):
        return LoginProtection(SimpleNamespace(login_failure_window=window), settings.auth_counters, captcha)

    absent = object()
    previous = app.dependency_overrides.get(get_login_protection, absent)
    app.dependency_overrides[get_login_protection] = protection
    try:
        yield
    finally:
        if previous is absent:
            app.dependency_overrides.pop(get_login_protection, None)
        else:
            app.dependency_overrides[get_login_protection] = previous


@pytest.fixture(autouse=True)
def offline_registration_captcha():
    """Temporary-user tests use a real verifier and a deterministic provider.

    Missing and invalid tokens are still rejected. Tests of custom provider
    outcomes can install their own dependency override after this fixture.
    """
    from app.routers.auth import get_turnstile_verifier
    from test_support.captcha import offline_turnstile_verifier

    absent = object()
    previous = app.dependency_overrides.get(get_turnstile_verifier, absent)
    app.dependency_overrides[get_turnstile_verifier] = offline_turnstile_verifier
    try:
        yield
    finally:
        if previous is absent:
            app.dependency_overrides.pop(get_turnstile_verifier, None)
        else:
            app.dependency_overrides[get_turnstile_verifier] = previous


def _database_target_is_safe_for_tests() -> bool:
    """Accept only local staging, or the workflow's ephemeral CI database."""

    try:
        validate_test_targets(settings.database_url)
    except StagingTargetError:
        return False
    return True


@pytest.fixture(scope="session", autouse=True)
def _reject_unsafe_database_target():
    try:
        targets = validate_test_targets(settings.database_url)
        preflight_local_staging(targets, settings.database_url)
    except StagingTargetError as exc:
        pytest.exit(
            f"Refusing to run tests outside the required ELETTRA test stack: {exc}",
            returncode=2,
        )
    yield


@pytest.fixture(autouse=True)
def isolate_image_provenance_for_unit_tests(monkeypatch, tmp_path):
    """Unit fixtures own their synthetic release identities, including in Docker.

    Real image startup/preflight is exercised separately without pytest. Tests
    explicitly exercising baked-file validation can override these paths.
    """
    if os.getenv("ELETTRA_TEST_USE_DEPLOYMENT_ENV") != "1":
        from app.services import runtime_release
        monkeypatch.setattr(runtime_release, "ELETTRA_CORE_IMAGE_COMMIT_PATH",
                            tmp_path / "absent-image-core-commit")
        monkeypatch.setattr(runtime_release, "ELETTRA_CORE_IMAGE_TREE_SHA256_PATH",
                            tmp_path / "absent-image-core-tree")

# ANSI color helpers
GREEN = "\x1b[32m"
RED = "\x1b[31m"
YELLOW = "\x1b[33m"
CYAN = "\x1b[36m"
BOLD = "\x1b[1m"
RESET = "\x1b[0m"
# Only emit ANSI in report files if user explicitly opts in via TEST_REPORT_COLOR=1
USE_COLOR = os.getenv("TEST_REPORT_COLOR") == "1"

# -----------------------------
# Sync TestClient fixture (session scope)
# -----------------------------
@pytest.fixture(scope="session")
def client():
    async def test_profile_store_ready():
        return "test fixture bypasses external MinIO startup probe"

    async def test_queue_schema_ready(_session):
        # Runtime readiness has dedicated unit tests. Most API tests target an
        # existing shared DB that intentionally is not migrated by the suite.
        return None

    original_profile_probe = main_module.probe_elevation_profiles_store
    original_schema_probe = main_module.validate_elevation_jobs_schema
    original_auth_schema_probe = main_module.validate_auth_attempts_schema
    original_supervision_schema_probe = main_module.validate_supervision_schema
    main_module.probe_elevation_profiles_store = test_profile_store_ready
    main_module.validate_elevation_jobs_schema = test_queue_schema_ready
    main_module.validate_auth_attempts_schema = test_queue_schema_ready
    main_module.validate_supervision_schema = test_queue_schema_ready
    try:
        with TestClient(app) as c:
            yield c
    finally:
        main_module.probe_elevation_profiles_store = original_profile_probe
        main_module.validate_elevation_jobs_schema = original_schema_probe
        main_module.validate_auth_attempts_schema = original_auth_schema_probe
        main_module.validate_supervision_schema = original_supervision_schema_probe

## Removed autouse temp-user provision to avoid overriding seeded users

# -----------------------------
# Global safety net: delete any leftover ephemeral users after the test session
# Ephemeral patterns: tmp_*@example.com, strong_*@example.com, updated_*@example.com
# -----------------------------
def _dsn_for_asyncpg() -> str:
    dsn = settings.database_url
    if dsn.startswith("postgresql+asyncpg://"):
        dsn = "postgresql://" + dsn.split("://", 1)[1]
    return dsn


@pytest.fixture(scope="session", autouse=True)
def _cleanup_ephemeral_users_after_session():
    if not _database_target_is_safe_for_tests():
        yield
        return
    # run tests
    yield
    # cleanup step
    async def _cleanup():
        import asyncpg
        conn = await asyncpg.connect(_dsn_for_asyncpg())
        try:
            await conn.execute(
                """
                DELETE FROM users
                WHERE email LIKE 'tmp_%@example.com'
                   OR email LIKE 'strong_%@example.com'
                   OR email LIKE 'updated_%@example.com'
                """
            )
        finally:
            await conn.close()

    asyncio.run(_cleanup())

# -----------------------------
# Async HTTP client fixture (function scope to avoid event loop scope issues)
# -----------------------------
@pytest.fixture()
async def async_client():
    # Use explicit transport to avoid httpx deprecation warning about 'app' shortcut
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

# -----------------------------
# Raw DB session (function scope)
# -----------------------------
@pytest.fixture()
async def db_session():
    async for session in get_async_session():
        yield session
        break

# Timing fixture (autouse)
@pytest.fixture(autouse=True)
def _timer(request):
    start = time.perf_counter()
    yield
    duration_ms = (time.perf_counter() - start) * 1000.0
    # attach duration to node for later retrieval by record()
    setattr(request.node, "_duration_ms", duration_ms)

# -----------------------------
# Report collector
# -----------------------------
@pytest.fixture(scope="module")
def report_collector(request):
    results = []
    yield results
    os.makedirs("tests/reports", exist_ok=True)
    module_name = getattr(request.module, "__report_module__", request.module.__name__)
    # Use timezone-aware UTC timestamp
    now_utc = datetime.now(timezone.utc)
    timestamp = now_utc.strftime("%Y%m%d_%H%M%S")
    txt_path = f"tests/reports/{module_name}_{timestamp}.txt"
    json_path = f"tests/reports/{module_name}_{timestamp}.json"

    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    failed = total - passed
    success_rate = (passed / total * 100.0) if total else 0.0

    # Write verbose text report
    with open(txt_path, "w", encoding="utf-8") as f:
        hdr = lambda s: f"{BOLD}{CYAN}{s}{RESET}" if USE_COLOR else s
        ok = lambda: f"{GREEN}PASS{RESET}" if USE_COLOR else "PASS"
        fail = lambda: f"{RED}FAIL{RESET}" if USE_COLOR else "FAIL"
        f.write(hdr(f"Verbose Report for {module_name} tests") + "\n")
        f.write(f"Generated (UTC): {now_utc.isoformat()}\n")
        f.write(f"App: {settings.app_name} v{settings.app_version}\n")
        f.write(f"Environment: Python {platform.python_version()} | Platform {platform.platform()}\n")
        f.write(f"Database URL (sanitized): {settings.database_url.split('@')[-1].rsplit(':',1)[0]}\n")
        summary_line = f"Total: {total}  Passed: {passed}  Failed: {failed}  Success: {success_rate:.1f}%"
        if USE_COLOR:
            if failed:
                summary_line = summary_line.replace(f"Failed: {failed}", f"Failed: {RED}{failed}{RESET}")
            summary_line = summary_line.replace(f"Passed: {passed}", f"Passed: {GREEN}{passed}{RESET}")
        f.write(summary_line + "\n")
        f.write(("="*80) + "\n\n")
        for idx, r in enumerate(results, start=1):
            status_colored = ok() if r['passed'] else fail()
            f.write(f"[{idx:02d}] Test: {r['name']}\n")
            f.write(f"     Status : {status_colored}\n")
            if r.get('duration_ms') is not None:
                f.write(f"     Duration: {r['duration_ms']:.2f} ms\n")
            if r['details']:
                f.write(f"     Details : {r['details']}\n")
            f.write("-"*80 + "\n")
        if failed:
            f.write("\nFailed Tests Summary:\n")
            for r in results:
                if not r['passed']:
                    f.write(f" - {r['name']}: {r['details']}\n")

    # Write JSON structured report
    with open(json_path, "w", encoding="utf-8") as jf:
        json.dump({
            "module": module_name,
            "generated_utc": now_utc.isoformat(),
            "app": {"name": settings.app_name, "version": settings.app_version},
            "environment": {
                "python": platform.python_version(),
                "platform": platform.platform()
            },
            "summary": {
                "total": total,
                "passed": passed,
                "failed": failed,
                "success_rate": success_rate
            },
            "results": results
        }, jf, indent=2)

# -----------------------------
# Helper to append results easily
# -----------------------------
@pytest.fixture
def record(report_collector, request):
    def _rec(name: str, passed: bool, details: str = ""):
        duration_ms = getattr(request.node, "_duration_ms", None)
        report_collector.append({
            "name": name,
            "passed": passed,
            "details": details,
            "duration_ms": duration_ms
        })
        assert passed, details  # Fail test if not passed
    return _rec
