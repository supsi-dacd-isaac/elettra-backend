import json
from starlette.requests import Request
from unittest.mock import AsyncMock

import pytest
from app.core.security_audit_config import SecurityAuditSettings
from app.services.security_audit import SecurityAudit
from app.services.recovery_worker import status
from app.services.supervision_privacy import event_metadata
from test_supervision_schema_pg import database,RUNTIME
from test_password_recovery_storage_pg import recovery,service,job


@pytest.mark.asyncio
async def test_recovery_signals_are_anonymous_sampled_and_never_identify_an_account(recovery):
    c=recovery.connection
    await c.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON public.auth_attempt_counters TO {RUNTIME}')
    audit=SecurityAudit(recovery.sessions,SecurityAuditSettings(hash_key='distinct-recovery-audit-key-over32characters',hash_key_version='v1',replica_id='test',storage_timeout_seconds=5))
    def request():return Request({'type':'http','client':('127.0.0.1',12345),'headers':[]})
    for _ in range(3):await audit.recovery(request(),accepted=True,subject='private-person@example.com')
    for _ in range(3):await audit.recovery(request(),accepted=False)
    assert not audit.failed and audit.sampled==4
    rows=await c.fetch('SELECT * FROM public.audit_events ORDER BY action')
    assert len(rows)==2
    assert all(r['category']=='security' and r['actor_kind']=='anonymous' and not r['actor_user_id'] and not r['owner_user_id'] and not r['resource_id'] for r in rows)
    assert 'private-person' not in json.dumps([dict(r) for r in rows],default=str)
    assert {r['action'] for r in rows}=={'auth.password_reset_requested','auth.password_reset_rejected'}
    assert {r['outcome'] for r in rows}=={'succeeded','denied'}


@pytest.mark.asyncio
async def test_sampling_storage_failure_is_redacted_and_reported(recovery,caplog):
    audit=SecurityAudit(recovery.sessions,SecurityAuditSettings(hash_key='distinct-recovery-audit-key-over32characters',hash_key_version='v1',replica_id='test'))
    audit.store.consume_limits=AsyncMock(side_effect=RuntimeError('private-dsn-and-token-canary'))
    await audit.recovery(Request({'type':'http','client':('127.0.0.1',12345),'headers':[]}),accepted=True,subject='private-email-canary@example.com')
    assert audit.failed and audit.failures==1 and 'canary' not in caplog.text


@pytest.mark.asyncio
async def test_maintenance_diagnostics_show_only_aggregate_queue_metadata(recovery):
    await job(recovery.connection)
    async with service(recovery,'maintainer') as sessions:result=await status(sessions)
    assert result['jobs']==[{'purpose':'reset_link','state':'queued','count':1}]
    assert 0<=result['oldest_pending_seconds']<30
    assert all(secret not in json.dumps(result) for secret in ['cipher','user_id','email','token','key'])


def test_monitoring_metadata_does_not_expose_secrets_or_unregistered_methods():
    assert event_metadata('account.password_changed',{'method':'password_recovery','password':'private'})=={'method':'password_recovery'}
    assert event_metadata('account.password_changed',{'method':'private'})=={}
    assert event_metadata('auth.password_reset_requested',{'endpoint':'password_reset_request','token':'private'})=={'endpoint':'password_reset_request'}


@pytest.mark.asyncio
async def test_accepted_recovery_signal_remains_listed_without_inflating_rejection_metric(recovery):
    from test_supervision_schema_pg import event
    from app.core.supervision_config import SupervisionSettings
    from app.schemas.supervision import OverviewFilters,EventFilters
    from app.services.supervision import SupervisionReader
    for action,outcome in [('auth.password_reset_requested','succeeded'),('auth.password_reset_rejected','denied'),('auth.captcha_rejected','denied')]:
        await event(recovery.connection,category='security',action=action,outcome=outcome,actor_kind='anonymous')
    async with recovery.admin_sessions() as db:
        reader=SupervisionReader(db,recovery.admin_sessions,None,None,SupervisionSettings())
        await reader.initialize()
        overview=await reader.overview(OverviewFilters())
        listing=await reader.events(EventFilters(category='security'))
        assert overview.security_rejections==2 and listing.total==3
