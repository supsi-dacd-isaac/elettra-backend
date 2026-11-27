"""Keep the live smoke test confined to local services and public test keys."""

import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest


spec = importlib.util.spec_from_file_location(
    "local_smoke", Path(__file__).resolve().parents[2] / "scripts/test_turnstile_local_stack.py",
)
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


def container(values):
    return {"Config": {"Env": [f"{key}={value}" for key, value in values.items()]},
            "NetworkSettings": {"Networks": {"elettra-local-network": {}}}}


def fixtures():
    frontend = container({"API_BACKEND_URL": "http://backend:8000", "TURNSTILE_MODE": "local",
                          "TURNSTILE_SITE_KEY": smoke.SITE_KEY})
    backend = container({"TURNSTILE_MODE": "local", "TURNSTILE_SECRET_KEY": smoke.SECRET_KEY,
                         "DATABASE_URL": "postgresql+asyncpg://test:synthetic-password@db:5432/elettra"})
    database = container({"POSTGRES_DB": "elettra", "POSTGRES_USER": "test", "POSTGRES_PASSWORD": "synthetic-password"})
    public = {"TURNSTILE_MODE": "local", "TURNSTILE_SITE_KEY": smoke.SITE_KEY}
    return frontend, backend, database, public


@pytest.mark.parametrize("mode", ["staging", "production"])
def test_live_smoke_refuses_real_environment_before_any_write(monkeypatch, mode):
    frontend, backend, database, public = fixtures()
    public["TURNSTILE_MODE"] = mode
    monkeypatch.setattr(smoke, "verify_container", lambda name, *_args: {
        "elettra-local-frontend": frontend, "elettra-local-api": backend, "elettra-local-db": database,
    }[name])
    api = Mock(return_value=(200, public))
    monkeypatch.setattr(smoke, "api", api)
    with pytest.raises(RuntimeError, match="official always-pass sitekey"):
        smoke.run()
    assert api.call_args_list[0].args == ("GET", "/elettra/runtime-config.json")
    assert api.call_count == 1


@pytest.mark.parametrize("url", [
    "postgresql+asyncpg://test:synthetic-password@production.example:5432/elettra",
    "postgresql+asyncpg://test:synthetic-password@db:5432/other_database",
])
def test_local_smoke_refuses_a_different_database(url):
    _, backend, database, _ = fixtures()
    backend["Config"]["Env"].append("DATABASE_URL=" + url)
    with pytest.raises(RuntimeError, match="named local db service"):
        smoke.require_local_data_target(backend, database)


def test_frontend_cannot_publish_the_secret():
    frontend, backend, _, public = fixtures()
    public["TURNSTILE_SECRET_KEY"] = smoke.SECRET_KEY
    with pytest.raises(RuntimeError, match="must not be published"):
        smoke.require_test_configuration(frontend, backend, public)


def test_frontend_cannot_proxy_the_live_smoke_to_a_remote_backend():
    frontend, backend, _, public = fixtures()
    frontend["Config"]["Env"].append("API_BACKEND_URL=https://production.example")
    with pytest.raises(RuntimeError, match="named local backend"):
        smoke.require_test_configuration(frontend, backend, public)


def test_cleanup_refuses_an_account_not_owned_by_the_smoke(monkeypatch):
    run = Mock()
    monkeypatch.setattr(smoke.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="outside the owned temporary account"):
        smoke.remove_owned_account("operator@example.com", "11111111-1111-4111-8111-111111111111")
    run.assert_not_called()
