"""Server-side Turnstile verification, independent of HTTP routes and database."""

import asyncio
from typing import Literal

import httpx

from app.core.turnstile_config import TurnstileSettings


SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TurnstileAction = Literal["register", "login", "password_reset_request", "email_verification_request"]


class TurnstileVerificationError(Exception):
    """Stable application error; never expose provider responses or credentials."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class TurnstileVerifier:
    def __init__(
        self,
        settings: TurnstileSettings | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.settings = settings
        self.transport = transport

    async def verify(self, token: str | None, *, action: TurnstileAction) -> None:
        """Return only on verified success; all other outcomes fail closed.

        Cloudflare verifies token expiry and redemption. Local mode still calls
        Siteverify with a test secret, but uses the documented dummy response
        contract (hostname example.com, no action) instead of the live contract.
        No automatic retries: retrying a redemption requires idempotency handling.
        """
        if self.settings is None:
            raise TurnstileVerificationError("captcha_unavailable")
        if action not in {"register", "login", "password_reset_request", "email_verification_request"}:
            raise ValueError("Unsupported Turnstile action")
        if token is None or token == "":
            raise TurnstileVerificationError("captcha_required")
        if not isinstance(token, str) or not token.strip() or len(token) > 2048:
            raise TurnstileVerificationError("captcha_invalid")

        try:
            async with httpx.AsyncClient(
                timeout=self.settings.timeout_seconds,
                transport=self.transport,
                follow_redirects=False,
            ) as client:
                # Bound the entire request, not only each individual HTTP phase.
                response = await asyncio.wait_for(
                    client.post(
                        SITEVERIFY_URL,
                        data={
                            "secret": self.settings.secret_key.get_secret_value(),
                            "response": token,
                        },
                    ),
                    timeout=self.settings.timeout_seconds,
                )
            if response.status_code not in {200, 400}:
                raise TurnstileVerificationError("captcha_unavailable")
            result = response.json()
        except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
            # Do not include the HTTP exception: its request contains the secret.
            raise TurnstileVerificationError("captcha_unavailable") from None

        if not isinstance(result, dict) or type(result.get("success")) is not bool:
            raise TurnstileVerificationError("captcha_unavailable")
        errors = result.get("error-codes", [])
        if not isinstance(errors, list) or any(not isinstance(code, str) for code in errors):
            raise TurnstileVerificationError("captcha_unavailable")
        if result["success"] is False:
            if not errors or any(code not in {
                "missing-input-response", "invalid-input-response", "timeout-or-duplicate"
            } for code in errors):
                raise TurnstileVerificationError("captcha_unavailable")
            if "timeout-or-duplicate" in errors:
                raise TurnstileVerificationError("captcha_expired_or_duplicate")
            raise TurnstileVerificationError("captcha_invalid")
        if errors or response.status_code != 200:
            raise TurnstileVerificationError("captcha_unavailable")

        hostname = result.get("hostname")
        if not isinstance(hostname, str):
            raise TurnstileVerificationError("captcha_invalid")
        hostname = hostname.lower().rstrip(".")
        if self.settings.mode == "local":
            if token != "XXXX.DUMMY.TOKEN.XXXX" or hostname != "example.com":
                raise TurnstileVerificationError("captcha_invalid")
        elif hostname not in self.settings.allowed_hostnames or result.get("action") != action:
            raise TurnstileVerificationError("captcha_invalid")
