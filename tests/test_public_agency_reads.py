"""Offline resource/security regressions, without deployed DB or ASGI lifespan."""

import asyncio
from ipaddress import ip_network
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.public_agency_config import PublicAgencySettings
from app.core.public_read_limit import PublicReadLimiter, public_client_address
from app.services.public_agencies import PublicAgencyReads


def request(peer='198.51.100.10', forwarded=''):
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers={'x-real-ip': forwarded})


@pytest.mark.parametrize('peer,forwarded,trusted,expected', [
    ('10.0.0.2', '8.8.8.8', [], '10.0.0.2'),
    ('127.0.0.1', '8.8.8.8', [], '127.0.0.1'),
    ('198.51.100.10', '8.8.8.8', ['10.0.0.2/32'], '198.51.100.10'),
    ('10.0.0.2', '8.8.8.8', ['10.0.0.2/32'], '8.8.8.8'),
    ('10.0.0.2', '8.8.8.8, 1.1.1.1', ['10.0.0.2/32'], '10.0.0.2'),
    ('10.0.0.2', 'invalid', ['10.0.0.2/32'], '10.0.0.2'),
    ('::1', '2001:4860:4860::8888', ['::1/128'], '2001:4860:4860::8888'),
])
def test_forwarded_ip_requires_explicit_proxy(peer, forwarded, trusted, expected):
    assert public_client_address(request(peer, forwarded), [ip_network(n) for n in trusted]) == expected


@pytest.mark.parametrize('values', [dict(trusted_proxies=['0.0.0.0/0']), dict(trusted_proxies=['::/0']),
                                    dict(trusted_proxies=['*']), dict(max_client_keys=0),
                                    dict(requests_per_minute=0), dict(read_timeout_seconds=float('nan'))])
def test_invalid_or_unbounded_policies_are_rejected(values):
    with pytest.raises(ValidationError):
        PublicAgencySettings(**values)


def test_actual_limits_cannot_be_bypassed_by_test_environment_or_spoofed_ip(monkeypatch):
    monkeypatch.setenv('ELETTRA_TESTING', '1')
    limiter = PublicReadLimiter(PublicAgencySettings(requests_per_minute=2))
    limiter.enforce(request(forwarded='8.8.8.8'), now=100)
    limiter.enforce(request(forwarded='1.1.1.1'), now=101)
    with pytest.raises(HTTPException) as error:
        limiter.enforce(request(forwarded='9.9.9.9'), now=102)
    assert error.value.status_code == 429
    assert error.value.headers == {'Retry-After': '58', 'Cache-Control': 'no-store'}
    limiter.enforce(request(), now=160)


def test_rotating_clients_cannot_grow_state_or_evict_an_active_limit():
    limiter = PublicReadLimiter(PublicAgencySettings(requests_per_minute=1, max_client_keys=2))
    limiter.enforce(request('8.8.8.8'), now=100)
    limiter.enforce(request('1.1.1.1'), now=101)
    for peer in ['9.9.9.9', '8.8.8.8']:
        with pytest.raises(HTTPException) as error:
            limiter.enforce(request(peer), now=102)
        assert error.value.status_code == 429
    assert len(limiter._attempts) == 2
    limiter.enforce(request('9.9.9.9'), now=162)
    assert len(limiter._attempts) == 1


@pytest.mark.asyncio
async def test_concurrent_directory_misses_load_once_and_cached_reads_do_not_touch_db():
    reads = PublicAgencyReads(PublicAgencySettings())
    started, release = asyncio.Event(), asyncio.Event()
    async def query(*args):
        started.set(); await release.wait()
        return [{'id': uuid4(), 'agency_name': 'Alpha', 'gtfs_agency_id': 'A'}]
    reads._query = AsyncMock(side_effect=query)
    first = asyncio.create_task(reads.directory(None)); await started.wait()
    second = asyncio.create_task(reads.directory(None)); await asyncio.sleep(0)
    release.set(); a, b = await asyncio.gather(first, second)
    assert a == b == await reads.directory(None)
    assert reads._query.call_count == 1
    reads._expires = 0
    await reads.directory(None)
    assert reads._query.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['db', 'timeout', 'oversize', 'rows', 'invalid'])
async def test_failed_or_incomplete_reads_are_private_and_not_cached(failure):
    reads = PublicAgencyReads(PublicAgencySettings(max_directory_rows=1, max_response_bytes=1024, read_timeout_seconds=.02))
    row = {'id': uuid4(), 'agency_name': 'Alpha', 'gtfs_agency_id': 'A'}
    async def query(*args):
        if failure == 'db': raise SQLAlchemyError('PRIVATE-CANARY')
        if failure == 'timeout': await asyncio.sleep(1)
        if failure == 'rows': return [row, row]
        if failure == 'oversize': return [dict(row, agency_name='a' * 2000)]
        if failure == 'invalid': return [dict(row, id='PRIVATE-CANARY')]
    reads._query = AsyncMock(side_effect=query)
    with pytest.raises(HTTPException) as error:
        await reads.directory(None)
    assert error.value.status_code == 503
    assert 'PRIVATE-CANARY' not in str(error.value.detail)
    assert error.value.headers['Cache-Control'] == 'no-store'
    assert reads._cached is None
    reads._query = AsyncMock(return_value=[row])
    assert b'Alpha' in await reads.directory(None)


@pytest.mark.asyncio
async def test_cancelled_fill_does_not_poison_cache_or_hold_the_lock():
    reads = PublicAgencyReads(PublicAgencySettings())
    started = asyncio.Event()
    async def query(*args):
        started.set(); await asyncio.sleep(100)
    reads._query = AsyncMock(side_effect=query)
    task = asyncio.create_task(reads.directory(None)); await started.wait(); task.cancel()
    with pytest.raises(asyncio.CancelledError): await task
    reads._query = AsyncMock(return_value=[])
    assert b'"items":[]' in await reads.directory(None)
