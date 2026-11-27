"""Atomic PostgreSQL sliding windows shared by every authentication worker."""

import asyncio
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

    async def consume_limits(self, limits: tuple[AttemptLimit, ...], *, cleanup_batch_size: int = 64) -> int:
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
                    row.events = events
                    row.expires_at = max(events) + timedelta(seconds=item.window_seconds)
                    if retry_after:
                        break
                await self._cleanup(session, cleanup_batch_size)
        return retry_after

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
        try:
            retry_after = await asyncio.wait_for(self.store.consume_limits(
                limits, cleanup_batch_size=self.settings.cleanup_batch_size,
            ), timeout=self.settings.storage_timeout_seconds)
        except (SQLAlchemyError, asyncio.TimeoutError):
            raise HTTPException(status_code=503, detail="Authentication is temporarily unavailable. Please try again.") from None
        if type(retry_after) is not int or retry_after < 0:
            raise HTTPException(status_code=503, detail="Authentication is temporarily unavailable. Please try again.")
        if retry_after:
            raise HTTPException(status_code=429, detail="Too many requests. Please try again later.",
                                headers={"Retry-After": str(retry_after)})


async def validate_auth_attempts_schema(session) -> None:
    try:
        await session.execute(text("SELECT key_hash, events, expires_at FROM public.auth_attempt_counters LIMIT 0"))
    except SQLAlchemyError:
        raise RuntimeError("Authentication counters are unavailable. Apply db/migrations/012_auth_attempt_counters.sql before startup.") from None
