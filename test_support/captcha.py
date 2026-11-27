"""Offline CAPTCHA provider used by tests that create temporary accounts."""

from urllib.parse import parse_qs

import httpx

from app.core.turnstile import SITEVERIFY_URL, TurnstileVerifier
from app.core.turnstile_config import TurnstileSettings


CAPTCHA_TEST_TOKEN = "XXXX.DUMMY.TOKEN.XXXX"
CAPTCHA_TEST_SECRET = "1x0000000000000000000000000000000AA"


def offline_turnstile_verifier() -> TurnstileVerifier:
    """Run the real verifier against a provider that accepts only a dummy token."""
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == SITEVERIFY_URL
        assert request.method == "POST"
        fields = parse_qs(request.content.decode(), keep_blank_values=True)
        assert fields.get("secret") == [CAPTCHA_TEST_SECRET]
        if fields.get("response") != [CAPTCHA_TEST_TOKEN]:
            return httpx.Response(200, json={
                "success": False, "error-codes": ["invalid-input-response"],
            })
        return httpx.Response(200, json={"success": True, "hostname": "example.com"})

    return TurnstileVerifier(
        TurnstileSettings(mode="local", secret_key=CAPTCHA_TEST_SECRET),
        transport=httpx.MockTransport(handler),
    )
