"""Read-only, bounded agency metadata; one cached directory per API worker."""

import asyncio
from functools import lru_cache
import time

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_cached_settings
from app.core.public_read_limit import PublicReadLimiter
from app.models import GtfsAgencies
from app.schemas.database import GtfsAgenciesRead
from app.schemas.responses import PublicAgencyDirectory

# Bound text retrieved from legacy TEXT columns without rewriting stored data.
MAX_FIELD_CHARACTERS = 4096


def unavailable():
    return HTTPException(503, 'Agency directory is temporarily unavailable.',
                         headers={'Cache-Control': 'no-store', 'Retry-After': '5'})


def bounded_columns(names):
    return [GtfsAgencies.id, *(func.left(getattr(GtfsAgencies, name), MAX_FIELD_CHARACTERS + 1).label(name)
                              for name in names if name != 'id')]


def validate_fields(rows):
    if any(isinstance(value, str) and len(value) > MAX_FIELD_CHARACTERS for row in rows for value in row.values()):
        raise unavailable()


class PublicAgencyReads:
    def __init__(self, policy):
        self.policy = policy
        self.limiter = PublicReadLimiter(policy)
        self._cached = None
        self._expires = 0
        self._fill = asyncio.Lock()

    async def _query(self, db, query):
        # Both endpoints use SELECTs only. Timeout is transaction-local and does
        # not change the pool's settings or any database objects.
        milliseconds = max(1, int(self.policy.read_timeout_seconds * 1000))
        await db.execute(text(f"SET LOCAL statement_timeout = '{milliseconds}ms'"))
        result = await db.stream(query, execution_options={'yield_per': 100})
        rows, text_bytes = [], 0
        try:
            async for row in result.mappings():
                row = dict(row)
                validate_fields([row])
                text_bytes += sum(len(value.encode('utf-8')) for value in row.values() if isinstance(value, str))
                if text_bytes > self.policy.max_response_bytes:
                    raise unavailable()
                rows.append(row)
        finally:
            await result.close()
        return rows

    def _checked_bytes(self, body):
        if len(body) > self.policy.max_response_bytes:
            raise unavailable()
        return body

    async def directory(self, db):
        if self._cached is not None and time.monotonic() < self._expires:
            return self._cached
        try:
            async with asyncio.timeout(self.policy.read_timeout_seconds):
                async with self._fill:
                    if self._cached is not None and time.monotonic() < self._expires:
                        return self._cached
                    rows = await self._query(db, select(*bounded_columns(['agency_name', 'gtfs_agency_id']))
                                             .order_by(GtfsAgencies.agency_name, GtfsAgencies.id)
                                             .limit(self.policy.max_directory_rows + 1))
                    if len(rows) > self.policy.max_directory_rows:
                        raise unavailable()  # Never cache or return an incomplete list.
                    body = self._checked_bytes(PublicAgencyDirectory(items=rows).model_dump_json().encode())
                    self._cached = body
                    self._expires = time.monotonic() + self.policy.cache_seconds
                    return body
        except (TimeoutError, SQLAlchemyError, ValidationError):
            raise unavailable() from None

    async def legacy(self, db, *, skip, limit, search):
        # Keep the existing fields, pagination and wildcard-search semantics.
        names = list(GtfsAgenciesRead.model_fields)
        query = select(*bounded_columns(names)).order_by(GtfsAgencies.agency_name, GtfsAgencies.id.asc())
        if search:
            query = query.where(GtfsAgencies.agency_name.ilike(f'%{search.lower()}%') |
                                GtfsAgencies.gtfs_agency_id.ilike(f'%{search.lower()}%'))
        try:
            async with asyncio.timeout(self.policy.read_timeout_seconds):
                rows = await self._query(db, query.offset(skip).limit(limit))
                adapter = TypeAdapter(list[GtfsAgenciesRead])
                return self._checked_bytes(adapter.dump_json(adapter.validate_python(rows)))
        except (TimeoutError, SQLAlchemyError, ValidationError):
            raise unavailable() from None


@lru_cache(maxsize=1)
def get_public_agency_reads():
    return PublicAgencyReads(get_cached_settings().public_agencies)
