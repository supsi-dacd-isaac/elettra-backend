"""Verify the official public Turnstile test responses without loading deployment settings."""
import asyncio

from app.core.turnstile import TurnstileVerifier, TurnstileVerificationError
from app.core.turnstile_config import TURNSTILE_TEST_SECRET_KEYS, TurnstileSettings

from test_support.captcha import CAPTCHA_TEST_TOKEN


async def main():
    expected = {"1": "success", "2": "captcha_invalid", "3": "captcha_expired_or_duplicate"}
    for key in sorted(TURNSTILE_TEST_SECRET_KEYS):
        verifier = TurnstileVerifier(TurnstileSettings(mode="development", secret_key=key))
        try:
            await verifier.verify(CAPTCHA_TEST_TOKEN, action="login")
        except TurnstileVerificationError as error:
            result = error.code
        else:
            result = "success"
        if result != expected[key[0]]:
            raise RuntimeError(f"Siteverify returned {result}, expected {expected[key[0]]}")
        print("Siteverify:", result)


if __name__ == "__main__":
    asyncio.run(main())
