"""Operator transitions, complete-data deltas and credentials on disposable PG."""
import asyncio
import json
from uuid import uuid4

from passlib.context import CryptContext
import pytest
from sqlalchemy.exc import IntegrityError

from app.services.supervisor_provisioning import (
    ProvisioningError, create_supervisor, set_supervisor_role,
)
from test_supervision_api_pg import supervision  # noqa: F401
from test_auth_sessions_pg import lifecycle, login, headers, PASSWORD  # noqa: F401
from test_supervision_schema_pg import database, seed_owner  # noqa: F401
from test_supervisor_provisioning_pg import activate, session_row
from test_support.database_preservation import database_snapshot, assert_database_preserved


async def transition(db, user, *, role='supervisor', agency_id=None):
    return await set_supervisor_role(db.admin_sessions, user_id=user, role=role,
                                     agency_id=agency_id, reason='Reviewed global identity')


def unchanged_except(before, after, *tables):
    """All schemas/tables, typed values, FKs, sequences and LOs are compared."""
    for name in tables:
        before['tables'].pop('public.' + name)
        after['tables'].pop('public.' + name)
    assert_database_preserved(before, after)


@pytest.mark.asyncio
@pytest.mark.parametrize('initial_role', ['admin', 'analyst', 'viewer', 'supervisor'])
async def test_conversion_preserves_all_business_rows_and_exact_historical_snapshots(supervision, initial_role):
    x, d = supervision, supervision.data
    await x.c.execute('UPDATE public.users SET role=$1 WHERE id=$2', initial_role, d.owner)
    await x.c.execute('CREATE SCHEMA extra_preservation; CREATE TABLE extra_preservation.saved(id serial PRIMARY KEY, payload bytea, data jsonb)')
    try:
        await x.c.execute("INSERT INTO extra_preservation.saved(payload,data) VALUES($1,$2);", b'\x00\xff', json.dumps({'old': [None, 'historical']}))
        await x.c.execute("SELECT lo_from_bytea(0,decode('00ff','hex'))")
        first, second = await session_row(x.db, d.owner, d.agency), await session_row(x.db, d.owner, d.agency)
        await x.c.execute("UPDATE public.auth_sessions SET ended_at=clock_timestamp(),end_reason='logout' WHERE id=$1", first['id'])
        sessions = await x.c.fetch('SELECT * FROM public.auth_sessions ORDER BY id')
        users = await x.c.fetch('SELECT * FROM public.users ORDER BY id')
        history = await x.c.fetch('SELECT * FROM public.audit_events ORDER BY id')
        before = await database_snapshot(x.c)
        result = await transition(x.db, d.owner)
        assert result.changed and result.previous_role == initial_role
        assert result.previous_agency_id == d.agency and result.agency_id is None
        assert result.revoked_sessions == 1 and result.preserved_resources == 8
        after = await database_snapshot(x.c)
        unchanged_except(before, after, 'users', 'auth_sessions', 'audit_events', 'supervision_agency_provenance')
        now_users = await x.c.fetch('SELECT * FROM public.users ORDER BY id')
        for old, new in zip(users, now_users, strict=True):
            expected = dict(old)
            if old['id'] == d.owner:
                expected.update(role='supervisor', company_id=None)
            assert dict(new) == expected
        now_sessions = await x.c.fetch('SELECT * FROM public.auth_sessions ORDER BY id')
        for old, new in zip(sessions, now_sessions, strict=True):
            expected = dict(old)
            if old['id'] == second['id']:
                assert new['ended_at'] is not None
                expected.update(ended_at=new['ended_at'], end_reason='agency_changed' if initial_role == 'supervisor' else 'role_changed')
            assert dict(new) == expected
        assert await x.c.fetch('SELECT * FROM public.audit_events WHERE operation_id IS DISTINCT FROM $1 ORDER BY id', result.operation_id) == history
        provenance = await x.c.fetch('SELECT * FROM public.supervision_agency_provenance')
        assert len(provenance) == 8 and {r['owner_user_id'] for r in provenance} == {d.owner}
        assert {r['agency_id'] for r in provenance} == {d.agency}
        assert {r['agency_name'] for r in provenance} == {'Agency A'}
        assert {r['operation_id'] for r in provenance} == {result.operation_id}
        assert d.pred not in {r['resource_id'] for r in provenance}  # real creation snapshots stay authoritative
        event = await x.c.fetchrow("SELECT * FROM public.audit_events WHERE operation_id=$1 AND resource_type='user'", result.operation_id)
        metadata = json.loads(event['metadata'])
        assert event['action'] == ('account.agency_changed' if initial_role == 'supervisor' else 'account.role_changed')
        assert metadata['previous_agency_id'] == str(d.agency) and metadata['previous_agency_name'] == 'Agency A'
        assert event['resource_agency_id'] is event['resource_agency_name'] is None
        revocation = await x.c.fetchrow("SELECT * FROM public.audit_events WHERE operation_id=$1 AND action='auth.session_revoked'", result.operation_id)
        assert revocation['resource_agency_id'] == d.agency
        baseline = await database_snapshot(x.c)
        repeated = await transition(x.db, d.owner)
        assert not repeated.changed and repeated.operation_id is None
        assert_database_preserved(baseline, await database_snapshot(x.c))
    finally:
        await x.c.execute('DROP SCHEMA extra_preservation CASCADE; SELECT lo_unlink(oid) FROM pg_largeobject_metadata')


@pytest.mark.asyncio
@pytest.mark.parametrize('storage', ['event', 'provenance'])
async def test_conversion_rolls_back_every_change_on_provenance_or_audit_failure(supervision, storage):
    x, d = supervision, supervision.data
    await session_row(x.db, d.owner, d.agency)
    if storage == 'event':
        await x.c.execute(f"ALTER TABLE public.audit_events ADD CONSTRAINT reject_transition CHECK(action<>'account.role_changed' OR owner_user_id<>'{d.owner}'::uuid)")
    else:
        await x.c.execute("ALTER TABLE public.supervision_agency_provenance ADD CONSTRAINT reject_transition CHECK(resource_kind<>'optimization')")
    before = await database_snapshot(x.c)
    with pytest.raises(IntegrityError, match='reject_transition'):
        await transition(x.db, d.owner)
    assert_database_preserved(before, await database_snapshot(x.c))


@pytest.mark.asyncio
@pytest.mark.parametrize('ordinary_role', ['admin', 'analyst', 'viewer'])
async def test_demotion_requires_explicit_valid_agency_and_retains_first_provenance(supervision, ordinary_role):
    x, d = supervision, supervision.data
    await transition(x.db, d.owner)
    before = await database_snapshot(x.c)
    for agency in (None, uuid4()):
        with pytest.raises(ProvisioningError, match='agency'):
            await transition(x.db, d.owner, role=ordinary_role, agency_id=agency)
        assert_database_preserved(before, await database_snapshot(x.c))
    provenance = await x.c.fetch('SELECT * FROM public.supervision_agency_provenance ORDER BY resource_kind,resource_id')
    result = await transition(x.db, d.owner, role=ordinary_role, agency_id=d.other_agency)
    assert result.agency_id == d.other_agency
    assert await x.c.fetchval('SELECT company_id FROM public.users WHERE id=$1', d.owner) == d.other_agency
    # A later promotion never overwrites the original affiliation evidence.
    await transition(x.db, d.owner)
    assert await x.c.fetch('SELECT * FROM public.supervision_agency_provenance ORDER BY resource_kind,resource_id') == provenance


@pytest.mark.asyncio
async def test_conflicting_and_invalid_legacy_evidence_is_never_guessed(supervision):
    x, d = supervision, supervision.data
    await x.c.execute('UPDATE public.buses_models SET user_id=$1 WHERE id=$2', d.other, d.model)
    await x.c.execute("UPDATE public.yearly_analysis SET features=jsonb_set(features,'{_owner_user_id}','\"invalid\"') WHERE id=$1", d.analysis)
    result = await transition(x.db, d.owner)
    rows = await x.c.fetch('SELECT resource_kind,resource_id FROM public.supervision_agency_provenance')
    assert not {d.analysis, d.legacy, d.bus, d.opt}.intersection(r['resource_id'] for r in rows)
    assert result.preserved_resources > 0  # independently consistent depot/shift/auxiliary trip


@pytest.mark.asyncio
async def test_login_finishing_before_conversion_is_revoked_and_other_users_remain_untouched(database):
    c = database.connection
    agency, user = await seed_owner(c)
    other_agency, other = await seed_owner(c)
    await activate(database)
    other_session = await session_row(database, other, other_agency)
    tx = c.transaction()
    await tx.start()
    task = None
    try:
        await c.fetchrow('SELECT * FROM public.users WHERE id=$1 FOR UPDATE', user)
        task = asyncio.create_task(transition(database, user))
        for _ in range(200):
            await c.execute('SELECT pg_stat_clear_snapshot()')
            if await c.fetchval("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE pid<>pg_backend_pid() AND query LIKE 'LOCK TABLE public.users%' AND wait_event_type='Lock')"):
                break
            await asyncio.sleep(.01)
        assert not task.done()
        old_login = await session_row(database, user, agency)
        await tx.commit()
        tx = None
        result = await asyncio.wait_for(task, 15)
        assert result.revoked_sessions == 1
        assert await c.fetchval('SELECT end_reason FROM public.auth_sessions WHERE id=$1', old_login['id']) == 'role_changed'
        assert await c.fetchrow('SELECT * FROM public.auth_sessions WHERE id=$1', other_session['id']) == other_session
    finally:
        if tx is not None:
            await tx.rollback()
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_direct_creation_is_global_audited_login_capable_and_never_resets_existing_account(lifecycle, monkeypatch):
    x = lifecycle
    async def not_breached(password):
        assert password == PASSWORD
    monkeypatch.setattr('app.services.supervisor_provisioning.validate_password_breach', not_breached)
    result = await create_supervisor(x.db.admin_sessions, email='New.Supervisor@EXAMPLE.COM',
                                     full_name='Global supervisor', password=PASSWORD, reason='Approved new operator')
    row = await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1', result.user_id)
    assert row['company_id'] is None and row['email'] == 'new.supervisor@example.com'
    assert CryptContext(schemes=['bcrypt']).verify(PASSWORD, row['password_hash'])
    response = await x.client.post('/auth/login', json={'email': row['email'], 'password': PASSWORD})
    assert response.status_code == 200
    profile = await x.client.get('/auth/me', headers=headers(response))
    assert profile.json()['company_id'] is None and profile.json()['role'] == 'supervisor'
    event = await x.c.fetchrow('SELECT * FROM public.audit_events WHERE operation_id=$1', result.operation_id)
    assert event['action'] == 'account.created' and event['owner_user_id'] == result.user_id
    assert PASSWORD not in str(event) and row['password_hash'] not in str(event)
    before = await database_snapshot(x.c)
    with pytest.raises(ProvisioningError, match='already exists'):
        await create_supervisor(x.db.admin_sessions, email='NEW.SUPERVISOR@example.com',
                                full_name='Overwrite attempt', password=PASSWORD, reason='Duplicate attempt')
    assert_database_preserved(before, await database_snapshot(x.c))


@pytest.mark.asyncio
@pytest.mark.parametrize('payload', [dict(email='invalid'), dict(full_name=' '), dict(password='weak'),
                                     dict(password='é' * 40), dict(reason='bad\nreason')])
async def test_invalid_creation_leaves_every_table_unchanged(database, payload, monkeypatch):
    async def not_breached(_): pass
    monkeypatch.setattr('app.services.supervisor_provisioning.validate_password_breach', not_breached)
    before = await database_snapshot(database.connection)
    kwargs = dict(email='global@example.com', full_name='Global', password=PASSWORD, reason='Reviewed creation')
    kwargs.update(payload)
    with pytest.raises(ProvisioningError):
        await create_supervisor(database.admin_sessions, **kwargs)
    assert_database_preserved(before, await database_snapshot(database.connection))


@pytest.mark.asyncio
async def test_failed_creation_and_application_credentials_cannot_insert_an_account(database, monkeypatch):
    async def not_breached(_): pass
    monkeypatch.setattr('app.services.supervisor_provisioning.validate_password_breach', not_breached)
    await activate(database)
    kwargs = dict(email='global@example.com', full_name='Global', password=PASSWORD, reason='Reviewed creation')
    before = await database_snapshot(database.connection)
    with pytest.raises(ProvisioningError, match='migration owner'):
        await create_supervisor(database.sessions, **kwargs)
    assert_database_preserved(before, await database_snapshot(database.connection))
    await database.connection.execute("ALTER TABLE public.audit_events ADD CONSTRAINT reject_creation CHECK(action<>'account.created')")
    with pytest.raises(IntegrityError, match='reject_creation'):
        await create_supervisor(database.admin_sessions, **kwargs)
    assert_database_preserved(before, await database_snapshot(database.connection))


@pytest.mark.asyncio
async def test_restored_copy_proof_checks_all_tables_and_exact_allowed_deltas(supervision, tmp_path):
    from test_support.supervisor_transition_preservation import prove_conversion
    x, d = supervision, supervision.data
    await session_row(x.db, d.owner, d.agency)
    report = await prove_conversion(x.c, x.db.admin_sessions, d.owner, tmp_path)
    assert report['all_business_and_unrelated_rows_preserved']
    assert report['historical_sessions_events_preserved']
    assert report['preserved_resources'] == 8 and report['revoked_sessions'] == 1
    assert (tmp_path / 'conversion-verification.json').is_file()


@pytest.mark.asyncio
async def test_restored_copy_proof_rejects_unrelated_data_changes(supervision, monkeypatch):
    from test_support import supervisor_transition_preservation as proof
    x, d = supervision, supervision.data
    original = proof.set_supervisor_role
    async def damaged(*args, **kwargs):
        result = await original(*args, **kwargs)
        await x.c.execute("UPDATE public.users SET full_name='Unrelated unexpected change' WHERE id=$1", d.other)
        return result
    monkeypatch.setattr(proof, 'set_supervisor_role', damaged)
    with pytest.raises(AssertionError, match='unrelated row change'):
        await proof.prove_conversion(x.c, x.db.admin_sessions, d.owner, None)


@pytest.mark.asyncio
async def test_conflicting_agencies_cannot_become_falsely_consistent_by_detachment(supervision):
    x, d = supervision, supervision.data
    # Owner/model/bus still agree on one user, but the owner's new agency B
    # conflicts with recorded GTFS agency A. Removing B would otherwise make
    # the legacy prediction/shift look consistently attributable to A.
    await x.c.execute('UPDATE public.users SET company_id=$1 WHERE id=$2', d.other_agency, d.owner)
    await session_row(x.db, d.owner, d.other_agency)
    before = await database_snapshot(x.c)
    with pytest.raises(ProvisioningError, match='Ambiguous legacy agency evidence'):
        await transition(x.db, d.owner)
    assert_database_preserved(before, await database_snapshot(x.c))
