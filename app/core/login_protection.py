"""Conditional login CAPTCHA with shared, serialized failure accounting."""

import asyncio

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.core.auth_counter_config import AuthCounterSettings
from app.core.turnstile import TurnstileVerificationError


class LoginProtection:
    def __init__(self, store, settings: AuthCounterSettings, captcha):
        self.store = store
        self.settings = settings
        self.captcha = captcha

    async def authenticate(self, email: str, token: str | None, *, authenticate, finalize=None):
        """Return a user only after any required challenge and state commit.

        `authenticate(session)` performs the credential lookup using the same
        connection as the locked failure row. Both existing and unknown emails
        follow this flow; CAPTCHA is checked before querying account existence.
        """
        try:
            async with self.store.login_failure_window(
                email.strip().casefold(), window_seconds=self.settings.failure_window_seconds,
                timeout_seconds=self.settings.storage_timeout_seconds,
                cleanup_batch_size=self.settings.cleanup_batch_size,
            ) as failures:
                required = failures.count >= self.settings.login_failure_threshold
                if required or token is not None:
                    try:
                        if token is None or token == "":
                            raise TurnstileVerificationError("captcha_required")
                        await self.captcha.verify(token, action="login")
                    except TurnstileVerificationError as exc:
                        unavailable = exc.code == "captcha_unavailable"
                        raise HTTPException(
                            status_code=503 if unavailable else 403,
                            detail={
                                "code": exc.code,
                                "message": (
                                    "Security verification is unavailable. Please try again."
                                    if unavailable else "Security verification is required. Please try again."
                                ),
                                "captcha_required": True,
                            },
                        ) from None
                user = await asyncio.wait_for(
                    authenticate(failures.session), self.settings.storage_timeout_seconds,
                )
                if user is None:
                    count = await failures.record_failure()
                    required_next = count >= self.settings.login_failure_threshold
                else:
                    await failures.clear()
                    if finalize is not None:
                        finalized = await asyncio.wait_for(finalize(failures.session, user), self.settings.storage_timeout_seconds)
        except (SQLAlchemyError, asyncio.TimeoutError):
            raise HTTPException(
                status_code=503, detail="Authentication is temporarily unavailable. Please try again.",
            ) from None

        # The transaction has committed before returning an error or a user.
        if user is None:
            raise HTTPException(
                status_code=401,
                detail={
                    "code": "captcha_required" if required_next else "invalid_credentials",
                    "message": "Incorrect email or password",
                    "captcha_required": required_next,
                },
                headers={"WWW-Authenticate": "Bearer"},
            )
        return finalized if finalize is not None else user
