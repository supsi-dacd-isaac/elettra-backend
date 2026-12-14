"""Atomic PostgreSQL sliding windows shared by every authentication worker."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
import hashlib
import hmac
import json
import math
from typing import Literal, Protocol

from fastapi import HTTPException, Request
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.core.auth_counter_config import AuthCounterSettings
from app.core.rate_limit import _client_address
from app.models import AuthAttemptCounters


@dataclass(frozen=True)
class AttemptLimit:
    namespace: str
    dimension: Literal["ip", "account", "pair"]
    identity: str
    maximum: int
    window_seconds: int

    def __post_init__(self):
        if self.dimension not in {"ip", "account", "pair"} or not self.namespace:
            raise ValueError("Invalid authentication counter scope")
        if not 1 <= self.maximum <= 1000 or not 1 <= self.window_seconds <= 86400:
            raise ValueError("Invalid authentication counter limits")


class AttemptStore(Protocol):
    async def consume_limits(self, limits: tuple[AttemptLimit, ...], *, cleanup_batch_size: int) -> int: ...


class LoginFailureWindow:
    """A locked failure row and the session used for the credential lookup.

    Keep authentication in this session too: taking a second pooled connection
    while holding the counter lock can starve the pool under concurrent logins.
    """

    def __init__(self, session, row, window_seconds, timeout_seconds):
        self.session = session
        self._row = row
        self._window_seconds = window_seconds
        self._timeout_seconds = timeout_seconds

    @property
    def count(self) -> int:
        return len(self._row.events)

    async def _now(self):
        return await asyncio.wait_for(
            self.session.scalar(select(func.clock_timestamp())), self._timeout_seconds,
        )

    async def record_failure(self) -> int:
        now = await self._now()
        events = PostgresAuthAttemptStore._recent(self._row, now, self._window_seconds) + [now]
        self._row.events = sorted(events)[-1000:]
        self._row.expires_at = max(self._row.events) + timedelta(seconds=self._window_seconds)
        return self.count

    async def clear(self) -> None:
        now = await self._now()
        self._row.events = []
        self._row.expires_at = now


class PostgresAuthAttemptStore:
    def __init__(self, session_factory, hash_key: str):
        if not hash_key:
            raise ValueError("An authentication counter HMAC key is required")
        self.session_factory = session_factory
        self._hash_key = hash_key.encode("utf-8")

    def _key(self, namespace: str, dimension: str, identity: str, window_seconds: int) -> str:
        value = json.dumps([namespace, dimension, window_seconds, identity], ensure_ascii=False, separators=(",", ":"))
        return hmac.new(self._hash_key, value.encode("utf-8"), hashlib.sha256).hexdigest()

    async def _locked_row(self, session, key):
        # ON CONFLICT locks or creates the row atomically, including when a
        # concurrent cleanup removes the old row. Lock survives until commit.
        statement = insert(AuthAttemptCounters).values(
            key_hash=key, events=[], expires_at=func.clock_timestamp(),
        ).on_conflict_do_update(
            index_elements=[AuthAttemptCounters.key_hash], set_={"key_hash": key},
        ).returning(AuthAttemptCounters)
        return (await session.execute(statement)).scalar_one()

    @staticmethod
    def _recent(row, now, window_seconds):
        cutoff = now - timedelta(seconds=window_seconds)
        return sorted(event for event in row.events if event > cutoff)

    async def _cleanup(self, session, batch_size):
        # Never wait for another request's active counters, or scan/delete an
        # unbounded expired backlog in an authentication request.
        expired = select(AuthAttemptCounters.key_hash).where(
            AuthAttemptCounters.expires_at <= func.clock_timestamp(),
        ).order_by(AuthAttemptCounters.expires_at, AuthAttemptCounters.key_hash).limit(
            batch_size,
        ).with_for_update(skip_locked=True)
        await session.execute(delete(AuthAttemptCounters).where(
            AuthAttemptCounters.key_hash.in_(expired),
        ))

    async def consume_limits(self, limits: tuple[AttemptLimit, ...], *, cleanup_batch_size: int = 64,
                             _rejected_dimension: list[str] | None = None) -> int:
        retry, _ = await self.consume_limits_with_remaining(
            limits, cleanup_batch_size=cleanup_batch_size, _rejected_dimension=_rejected_dimension)
        return retry

    async def consume_limits_with_remaining(self, limits: tuple[AttemptLimit, ...], *, cleanup_batch_size: int = 64,
                                            _rejected_dimension: list[str] | None = None) -> tuple[int, int]:
        """Commit admitted attempts even if another dimension rejects the request.

        Every request locks IP, account, then pair, in a consistent order. A full
        IP budget stops processing before creating rows for attacker-supplied
        emails. Rejected buckets do not extend their windows or grow arrays.
        """
        ordered = sorted(limits, key=lambda item: (
            {"ip": 0, "account": 1, "pair": 2}[item.dimension], item.namespace,
        ))
        if len({(item.namespace, item.dimension) for item in ordered}) != len(ordered):
            raise ValueError("Duplicate authentication counter dimensions")
        retry_after = 0
        remaining = min((item.maximum for item in ordered), default=0)
        async with self.session_factory() as session:
            async with session.begin():
                for item in ordered:
                    row = await self._locked_row(session, self._key(
                        item.namespace, item.dimension, item.identity, item.window_seconds,
                    ))
                    # Use the DB's clock after acquiring the lock, not a worker's
                    # clock or a timestamp sampled before lock contention.
                    now = await session.scalar(select(func.clock_timestamp()))
                    events = self._recent(row, now, item.window_seconds)
                    if len(events) >= item.maximum:
                        release_at = events[len(events) - item.maximum] + timedelta(seconds=item.window_seconds)
                        retry_after = max(1, math.ceil((release_at - now).total_seconds()))
                    else:
                        events.append(now)
                    remaining = min(remaining, max(0, item.maximum - len(events)))
                    row.events = events
                    row.expires_at = max(events) + timedelta(seconds=item.window_seconds)
                    if retry_after:
                        if _rejected_dimension is not None:
                            _rejected_dimension.append(item.dimension)
                        break
                await self._cleanup(session, cleanup_batch_size)
        return retry_after, remaining

    async def record_login_failure(self, account: str, *, window_seconds: int = 600) -> int:
        if not 1 <= window_seconds <= 86400:
            raise ValueError("Invalid authentication failure window")
        key = self._key("login_failures", "account", account.strip().casefold(), window_seconds)
        async with self.session_factory() as session:
            async with session.begin():
                row = await self._locked_row(session, key)
                now = await session.scalar(select(func.clock_timestamp()))
                events = self._recent(row, now, window_seconds) + [now]
                row.events = sorted(events)[-1000:]
                row.expires_at = max(row.events) + timedelta(seconds=window_seconds)
                await self._cleanup(session, 64)
                return len(row.events)

    @asynccontextmanager
    async def login_failure_window(
        self, account: str, *, window_seconds: int, timeout_seconds: float, cleanup_batch_size: int,
    ):
        """Serialize check, authentication and outcome across all workers.

        The caller must raise credential rejection only after leaving this
        context so its recorded failure commits. Provider errors/cancellation
        roll back and release the lock without counting a password attempt.
        """
        if not 1 <= window_seconds <= 86400 or not 0 < timeout_seconds <= 30:
            raise ValueError("Invalid login failure window or deadline")
        key = self._key("login_failures", "account", account.strip().casefold(), window_seconds)
        async with self.session_factory() as session:
            async def open_window():
                row = await self._locked_row(session, key)
                now = await session.scalar(select(func.clock_timestamp()))
                row.events = self._recent(row, now, window_seconds)
                return LoginFailureWindow(session, row, window_seconds, timeout_seconds)

            async def commit_window():
                await self._cleanup(session, cleanup_batch_size)
                await session.commit()

            try:
                window = await asyncio.wait_for(open_window(), timeout_seconds)
                yield window
                await asyncio.wait_for(commit_window(), timeout_seconds)
            except BaseException:
                await session.rollback()
                raise

    async def count_login_failures(self, account: str, *, window_seconds: int = 600) -> int:
        if not 1 <= window_seconds <= 86400:
            raise ValueError("Invalid authentication failure window")
        key = self._key("login_failures", "account", account.strip().casefold(), window_seconds)
        async with self.session_factory() as session:
            result = (await session.execute(select(
                AuthAttemptCounters.events, func.clock_timestamp(),
            ).where(AuthAttemptCounters.key_hash == key))).one_or_none()
            if result is None:
                return 0
            events, now = result
            cutoff = now - timedelta(seconds=window_seconds)
            return sum(event > cutoff for event in events)

    async def clear_login_failures(self, account: str, *, window_seconds: int = 600) -> None:
        if not 1 <= window_seconds <= 86400:
            raise ValueError("Invalid authentication failure window")
        key = self._key("login_failures", "account", account.strip().casefold(), window_seconds)
        async with self.session_factory() as session:
            async with session.begin():
                await session.execute(delete(AuthAttemptCounters).where(AuthAttemptCounters.key_hash == key))

    async def cleanup_expired(self, *, batch_size: int = 64) -> None:
        if not 1 <= batch_size <= 1000:
            raise ValueError("Invalid authentication cleanup batch")
        async with self.session_factory() as session:
            async with session.begin():
                await self._cleanup(session, batch_size)


class AuthRequestLimiter:
    def __init__(self, store: AttemptStore, settings: AuthCounterSettings):
        self.store = store
        self.settings = settings

    async def enforce(self, kind: Literal["login", "register", "email_check"], request: Request, *, subject: str):
        if kind not in {"login", "register", "email_check"}:
            raise ValueError("Invalid authentication endpoint")
        policy = getattr(self.settings, "registration" if kind == "register" else kind)
        account = subject.strip().casefold()
        address = _client_address(request)
        limits = (
            AttemptLimit(kind, "ip", address, policy.ip_limit, policy.window_seconds),
            AttemptLimit(kind, "account", account, policy.account_limit, policy.window_seconds),
            AttemptLimit(kind, "pair", json.dumps([address, account]), policy.pair_limit, policy.window_seconds),
        )
        rejected_dimension = []
        extra = {'_rejected_dimension': rejected_dimension} if isinstance(self.store, PostgresAuthAttemptStore) else {}
        try:
            retry_after = await asyncio.wait_for(self.store.consume_limits(
                limits, cleanup_batch_size=self.settings.cleanup_batch_size, **extra,
            ), timeout=self.settings.storage_timeout_seconds)
        except (SQLAlchemyError, asyncio.TimeoutError):
            raise HTTPException(status_code=503, detail="Authentication is temporarily unavailable. Please try again.") from None
        if type(retry_after) is not int or retry_after < 0:
            raise HTTPException(status_code=503, detail="Authentication is temporarily unavailable. Please try again.")
        if retry_after:
            if rejected_dimension and hasattr(request, 'state'):
                request.state.auth_rate_limit_dimension = rejected_dimension[0]
            raise HTTPException(status_code=429, detail="Too many requests. Please try again later.",
                                headers={"Retry-After": str(retry_after)})


async def validate_auth_attempts_schema(session) -> None:
    try:
        await session.execute(text("SELECT key_hash, events, expires_at FROM public.auth_attempt_counters LIMIT 0"))
    except SQLAlchemyError:
        raise RuntimeError("Authentication counters are unavailable. Apply db/migrations/012_auth_attempt_counters.sql before startup.") from None
