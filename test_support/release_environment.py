"""Synthetic offline inputs for candidate image and configuration regressions."""
import base64
import json


def environment(mode, role):
    dev = mode in {"development", "local"}
    values = {
        "ELETTRA_DEPLOYMENT_ENV": mode,
        "APP_SECRET_KEY": "a" * 40, "AUDIT_HASH_KEY": "b" * 40, "AUDIT_HASH_KEY_VERSION": "1",
        "PASSWORD_RECOVERY_ENABLED": "true", "PASSWORD_RECOVERY_MODE": mode,
        "PASSWORD_RECOVERY_PUBLIC_BASE_URL": "http://localhost/elettra/" if dev else "https://frontend.example/elettra/",
    }
    for kind, offset in [("ENCRYPTION", 0), ("BINDING", 32)]:
        key = base64.b64encode(bytes(range(offset, offset + 32))).decode()
        values[f"PASSWORD_RECOVERY_{kind}_KEYS"] = json.dumps({"v1": key})
        values[f"PASSWORD_RECOVERY_ACTIVE_{kind}_KEY"] = "v1"
    if role == "api":
        values.update(TURNSTILE_MODE=mode, TURNSTILE_ALLOWED_HOSTNAMES="frontend.example",
                      TURNSTILE_SECRET_KEY="1x0000000000000000000000000000000AA" if dev else "c" * 40)
    else:
        values.update(PASSWORD_RECOVERY_WORKER_DATABASE_URL="postgresql://worker@db/test",
                      RECOVERY_MAIL_TRANSPORT="mailpit" if dev else "smtp",
                      RECOVERY_SMTP_HOST="mailpit" if dev else "smtp.example",
                      RECOVERY_SMTP_PORT="1025" if dev else "587",
                      RECOVERY_SMTP_TLS="none" if dev else "starttls", RECOVERY_SMTP_SENDER="elettra@supsi.ch")
        if not dev:
            values.update(RECOVERY_SMTP_USERNAME="user", RECOVERY_SMTP_PASSWORD="private-value-canary")
    return values
