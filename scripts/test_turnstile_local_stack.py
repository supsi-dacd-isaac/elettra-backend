#!/usr/bin/env python3
"""Live auth smoke test for the named localhost stack, using public dummy keys.

Creates one temporary analyst account and removes it in finally. No operator
credentials, browser automation, monkeypatches or application bypasses are used.
"""

import json
import os
import re
import time
import secrets
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen
from uuid import uuid4


FRONTEND = "http://127.0.0.1:55558"
SITE_KEY = "1x00000000000000000000AA"
SECRET_KEY = "1x0000000000000000000000000000000AA"
DUMMY_TOKEN = "XXXX.DUMMY.TOKEN.XXXX"


def docker(*args, input=None):
    return subprocess.check_output(["docker", *args], input=input, text=True, timeout=45)


def verify_container(name, service, port=None):
    container = json.loads(docker("inspect", name))[0]
    labels = container["Config"].get("Labels", {})
    if labels.get("com.docker.compose.project") != "elettra-local" or labels.get("com.docker.compose.service") != service:
        raise RuntimeError(f"{name} must belong to the named elettra-local/{service} service")
    if not container["State"]["Running"]:
        raise RuntimeError(f"{name} is not running")
    if port:
        published = container["NetworkSettings"]["Ports"].get(port[0], [])
        if published != [{"HostIp": "127.0.0.1", "HostPort": str(port[1])}]:
            raise RuntimeError(f"{name} must publish only the expected loopback port")
    return container


def environment(container):
    return {item.partition("=")[0]: item.partition("=")[2] for item in container["Config"]["Env"] if "=" in item}


def require_test_configuration(frontend, backend, public):
    if environment(frontend).get("API_BACKEND_URL") != "http://backend:8000":
        raise RuntimeError("Frontend must proxy only to the named local backend")
    expected_public = {"TURNSTILE_MODE": "local", "TURNSTILE_SITE_KEY": SITE_KEY}
    if any(environment(frontend).get(key) != value or public.get(key) != value for key, value in expected_public.items()):
        raise RuntimeError("Frontend must explicitly use local mode and the official always-pass sitekey")
    if "TURNSTILE_SECRET_KEY" in public or "TURNSTILE_SECRET_KEY" in environment(frontend):
        raise RuntimeError("The backend secret must not be published by the frontend")
    if environment(backend).get("TURNSTILE_MODE") != "local" or environment(backend).get("TURNSTILE_SECRET_KEY") != SECRET_KEY:
        raise RuntimeError("Backend must explicitly use local mode and the official always-pass secret")
    if environment(backend).get("ELETTRA_TESTING"):
        raise RuntimeError("Live checks must not use ELETTRA_TESTING")


def require_local_data_target(backend, database):
    target = urlparse(environment(backend).get("DATABASE_URL", ""))
    db = environment(database)
    if (target.scheme != "postgresql+asyncpg" or target.hostname != "db" or target.port != 5432
            or target.path != "/elettra" or db.get("POSTGRES_DB") != "elettra"
            or unquote(target.username or "") != db.get("POSTGRES_USER")
            or unquote(target.password or "") != db.get("POSTGRES_PASSWORD")):
        raise RuntimeError("Backend database must be the named local db service, with matching credentials")
    for container in (backend, database):
        if "elettra-local-network" not in container["NetworkSettings"]["Networks"]:
            raise RuntimeError("Backend and database must share the named local network")


def api(method, path, data=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request(FRONTEND + path, method=method, headers=headers,
                      data=json.dumps(data).encode() if data is not None else None)
    try:
        response = urlopen(request, timeout=20)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read()
        try:
            body = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            body = raw.decode()
        return response.status, body


def expect(result, status, code=None):
    actual, body = result
    if actual != status or code and body.get("detail", {}).get("code") != code:
        raise RuntimeError(f"Unexpected API result: expected HTTP {status}/{code}, received HTTP {actual}")
    return body


def remove_owned_account(email, user_id):
    """Fallback cleanup is constrained to the exact account created by this run."""
    if not email.startswith("tmp_turnstile_") or not email.endswith("@example.com") or not user_id:
        raise RuntimeError("Refusing cleanup outside the owned temporary account")
    sql = "DELETE FROM public.users WHERE id=:'owned_id'::uuid AND email=:'owned_email';\n"
    result = subprocess.run(
        ["docker", "exec", "-i", "elettra-local-db", "sh", "-c",
         'exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 '
         '-v "owned_id=$1" -v "owned_email=$2" --single-transaction', "cleanup", user_id, email],
        input=sql, text=True, capture_output=True, timeout=20,
    )
    if result.returncode:
        raise RuntimeError(f"Temporary account cleanup failed; inspect owned account {email}")


def mailbox_proof(email):
    port = int(os.getenv("VERIFICATION_TEST_INBOX_PORT", "18025"))
    base = f"http://127.0.0.1:{port}/api/v1"
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        with urlopen(base + "/messages", timeout=3) as response:
            messages = json.load(response)["messages"]
        for message in messages:
            if not any(recipient["Address"] == email for recipient in message["To"]):
                continue
            with urlopen(base + "/message/" + str(message["ID"]), timeout=3) as response:
                body = json.load(response)["Text"]
            match = re.search(r"#verify-email\?token=([A-Za-z0-9_-]{43})(?![A-Za-z0-9_-])", body)
            if match:
                return match.group(1)
        time.sleep(0.5)
    raise RuntimeError("The local verification worker did not deliver to Mailpit within 45 seconds")


def run():
    frontend = verify_container("elettra-local-frontend", "frontend", ("80/tcp", 55558))
    backend = verify_container("elettra-local-api", "backend", ("8000/tcp", 9005))
    database = verify_container("elettra-local-db", "db", ("5432/tcp", 9004))
    require_local_data_target(backend, database)
    public = expect(api("GET", "/elettra/runtime-config.json"), 200)
    require_test_configuration(frontend, backend, public)
    schema = expect(api("GET", "/openapi.json"), 200)["components"]["schemas"]
    assert "captcha_token" in schema["UserRegister"]["required"]
    assert "captcha_token" not in schema["UserLogin"]["required"]
    assert "captcha_token" in schema["UserLogin"]["properties"]
    if expect(api("GET", "/health"), 200).strip().lower() != "ok":
        raise RuntimeError("Frontend liveness response is invalid")
    expect(api("GET", "/api/v1/version"), 200)

    agencies = expect(api("GET", "/api/v1/agency/agencies/?limit=1"), 200)
    if not agencies:
        raise RuntimeError("The local snapshot must contain at least one agency")
    availability = expect(api("GET", "/auth/email-verification/config"), 200)
    if not availability["registration_enabled"]:
        raise RuntimeError("Enable the local verification stack, including its Mailpit worker, before this signup test")
    check_mail = """from app.core.config import get_cached_settings
cfg=get_cached_settings().email_verification
assert cfg.mode=='local' and cfg.mail.transport=='mailpit', 'Expected the local mail sink'
"""
    docker("exec", "-i", "elettra-local-api", "python", "-", input=check_mail)
    email = "tmp_turnstile_" + uuid4().hex + "@example.com"
    # Separators prevent accidental forbidden triples/sequences in the fixture.
    password = "Q!a7!" + "!".join(f"{byte:02x}" for byte in secrets.token_bytes(12))
    account = {"email": email, "full_name": "Temporary Turnstile smoke test",
               "company_id": agencies[0]["id"]}
    token = None
    user_id = None
    try:
        expect(api("POST", "/auth/register", account), 422)
        expect(api("POST", "/auth/register", account | {"captcha_token": ""}), 403, "captcha_required")
        expect(api("POST", "/auth/register", account | {"captcha_token": "invalid-test-token"}), 403, "captcha_invalid")
        assert expect(api("POST", "/auth/register", account | {"captcha_token": DUMMY_TOKEN}), 202) == {"status": "accepted"}
        proof = mailbox_proof(email)
        confirmed = expect(api("POST", "/auth/email-verification/confirm", {
            "token": proof, "full_name": account["full_name"], "company_id": account["company_id"],
            "new_password": password, "confirm_password": password,
        }), 200)
        assert confirmed == {"status": "completed"}
        credentials = {"email": email, "password": password}
        token = expect(api("POST", "/auth/login", credentials), 200)["access_token"]
        profile = expect(api("GET", "/auth/me", token=token), 200)
        user_id = profile["id"]
        assert profile["role"] == "analyst" and profile["email"] == email
        print("Registration CAPTCHA, Mailpit confirmation and first login passed.")
        for attempt in range(1, 4):
            body = expect(api("POST", "/auth/login", credentials | {"password": "synthetic-wrong-password"}), 401)
            assert body["detail"]["captcha_required"] is (attempt == 3)
        expect(api("POST", "/auth/login", credentials), 403, "captcha_required")
        expect(api("POST", "/auth/login", credentials | {"captcha_token": "invalid-test-token"}), 403, "captcha_invalid")
        token = expect(api("POST", "/auth/login", credentials | {"captcha_token": DUMMY_TOKEN}), 200)["access_token"]
        token = expect(api("POST", "/auth/login", credentials), 200)["access_token"]
        print("Login: real password/JWT verified; three failures require CAPTCHA; verified success resets the gate.")
    finally:
        if user_id:
            try:
                removed = token and api("DELETE", "/auth/me", token=token)[0] == 204
            except Exception:
                removed = False
            if not removed:
                remove_owned_account(email, user_id)
            if token:
                expect(api("GET", "/auth/me", token=token), 401)
            print("Temporary account removed; request budgets retain their normal expiry.")

    # Use the running container's actual verifier against Cloudflare's official
    # failure/expired secrets. This does not change the app's runtime config.
    provider_check = '''
import asyncio
from app.core.turnstile import TurnstileVerifier, TurnstileVerificationError
from app.core.turnstile_config import TurnstileSettings
async def main():
    for prefix, expected in [("2", "captcha_invalid"), ("3", "captcha_expired_or_duplicate")]:
        verifier = TurnstileVerifier(TurnstileSettings(mode="local", secret_key=prefix+"x0000000000000000000000000000000AA"))
        try:
            await verifier.verify("XXXX.DUMMY.TOKEN.XXXX", action="login")
        except TurnstileVerificationError as error:
            assert error.code == expected, error.code
            print("Live provider test:", error.code)
        else:
            raise AssertionError("Expected provider rejection")
asyncio.run(main())
'''
    print(docker("exec", "-i", "elettra-local-api", "python", "-", input=provider_check).strip())
    print("PASS: live local stack and official Cloudflare test responses verified.")


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        print(f"FAIL: {type(error).__name__}: {error}", file=sys.stderr)
        sys.exit(1)
