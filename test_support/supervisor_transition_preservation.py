"""Full restored-copy conversion proof; caller must supply an isolated connection."""
from copy import deepcopy
import json

from sqlalchemy import select

from app.services.supervision_context import WORK_MODELS, work_context
from app.services.supervisor_provisioning import set_supervisor_role
from test_support.database_preservation import (
    _copy_digest, assert_database_preserved, database_snapshot,
)


async def prove_conversion(connection, sessions, user_id, output):
    """Only the restore-only runner/guarded PG fixtures call this helper.

    Compare ALL tables, allowing exactly the target's role/agency, active-session
    end fields, and verified new operation events/provenance. Whole other rows
    are still hashed, including other users in those four changed tables.
    """
    c = connection
    user = await c.fetchrow('SELECT * FROM public.users WHERE id=$1', user_id)
    if not user or user['company_id'] is None:
        raise ValueError('The explicit copied target must have an existing affiliation.')
    old_sessions = await c.fetch('SELECT * FROM public.auth_sessions WHERE user_id=$1 ORDER BY id', user_id)
    candidates = {}
    async with sessions() as session:
        for kind in WORK_MODELS:
            ctx = work_context(kind, include_provenance=False)
            rows = (await session.execute(select(ctx.c.id, ctx.c.agency_id, ctx.c.agency_name).where(
                ctx.c.owner_user_id == user_id, ctx.c.agency_context_source == 'derived_current'))).all()
            for rid, agency, name in rows:
                existing = await c.fetchval('SELECT EXISTS(SELECT 1 FROM public.supervision_agency_provenance WHERE resource_kind=$1 AND resource_id=$2)', kind, rid)
                if not existing:
                    candidates[kind, rid] = (agency, name)
    before = await database_snapshot(c)
    baseline_other = {}
    for name, predicate in [('users', f"id <> '{user_id}'::uuid"),
                            ('auth_sessions', f"user_id <> '{user_id}'::uuid")]:
        baseline_other[name] = await _copy_digest(c, f'SELECT * FROM public.{name} WHERE {predicate} ORDER BY id')
    result = await set_supervisor_role(sessions, user_id=user_id, role='supervisor', reason='Isolated restored-copy preservation proof')
    after = await database_snapshot(c)
    if not result.changed or result.preserved_resources != len(candidates):
        raise AssertionError('Unexpected target transition or attribution count.')
    current = dict(await c.fetchrow('SELECT * FROM public.users WHERE id=$1', user_id))
    expected = dict(user)
    expected.update(role='supervisor', company_id=None)
    if current != expected:
        raise AssertionError('Unexpected target account change.')
    current_sessions = await c.fetch('SELECT * FROM public.auth_sessions WHERE user_id=$1 ORDER BY id', user_id)
    if len(current_sessions) != len(old_sessions):
        raise AssertionError('Session insertion/deletion during conversion.')
    active = 0
    for old, new in zip(old_sessions, current_sessions, strict=True):
        expected = dict(old)
        if old['ended_at'] is None:
            active += 1
            if new['ended_at'] is None:
                raise AssertionError('Outstanding session not revoked.')
            expected.update(ended_at=new['ended_at'], end_reason='agency_changed' if user['role'] == 'supervisor' else 'role_changed')
        if dict(new) != expected:
            raise AssertionError('A session snapshot or unexpected field changed.')
    if active != result.revoked_sessions:
        raise AssertionError('Unexpected revoked-session count.')
    events = await c.fetch('SELECT * FROM public.audit_events WHERE operation_id=$1', result.operation_id)
    if len(events) != 1 + active or any(e['owner_user_id'] != user_id or e['actor_kind'] != 'system' for e in events):
        raise AssertionError('Unexpected operation events.')
    transition_action = 'account.agency_changed' if user['role'] == 'supervisor' else 'account.role_changed'
    transition = [e for e in events if e['action'] == transition_action and e['resource_type'] == 'user' and e['resource_id'] == user_id]
    if len(transition) != 1:
        raise AssertionError('Missing or duplicate transition event.')
    metadata = json.loads(transition[0]['metadata'])
    if metadata['previous_agency_id'] != str(user['company_id']) or metadata['previous_role'] != user['role']:
        raise AssertionError('Previous affiliation evidence missing.')
    revoked_ids = {s['id'] for s in old_sessions if s['ended_at'] is None}
    if {e['resource_id'] for e in events if e['action'] == 'auth.session_revoked'} != revoked_ids:
        raise AssertionError('Unexpected session revocation events.')
    provenance = await c.fetch('SELECT * FROM public.supervision_agency_provenance WHERE operation_id=$1', result.operation_id)
    if len(provenance) != len(candidates):
        raise AssertionError('Unexpected provenance insertion count.')
    for row in provenance:
        if (row['owner_user_id'] != user_id or row['basis'] != 'owner_affiliation_before_global_scope'
                or candidates.get((row['resource_kind'], row['resource_id'])) != (row['agency_id'], row['agency_name'])):
            raise AssertionError('Unexpected provenance value.')
    # Re-hash changed tables with just the reviewed row/field delta removed.
    # UUIDs come from typed IDs, never arbitrary CLI SQL or business strings.
    old_filtered, new_filtered = deepcopy(before), deepcopy(after)
    filters = {'users': f"id <> '{user_id}'::uuid", 'auth_sessions': f"user_id <> '{user_id}'::uuid",
               'audit_events': f"operation_id IS DISTINCT FROM '{result.operation_id}'::uuid",
               'supervision_agency_provenance': f"operation_id <> '{result.operation_id}'::uuid"}
    for name, predicate in filters.items():
        key = 'public.' + name
        order = 'resource_kind,resource_id' if name == 'supervision_agency_provenance' else 'id'
        restored = await _copy_digest(c, f'SELECT * FROM public.{name} WHERE {predicate} ORDER BY {order}')
        baseline = baseline_other.get(name, before['tables'][key])
        if any(baseline[field] != restored[field] for field in ('rows', 'bytes', 'sha256')):
            raise AssertionError('Unexpected historical or unrelated row change: ' + key)
        new_filtered['tables'][key] = old_filtered['tables'][key]
    assert_database_preserved(old_filtered, new_filtered)
    repeated = await set_supervisor_role(sessions, user_id=user_id, role='supervisor', reason='Isolated idempotency proof')
    if repeated.changed:
        raise AssertionError('Repeated conversion was not a no-op.')
    assert_database_preserved(after, await database_snapshot(c))
    report = {'user_id': str(user_id), 'operation_id': str(result.operation_id),
              'all_tables_checked': len(before['tables']), 'baseline_rows': sum(t['rows'] for t in before['tables'].values()),
              'all_business_and_unrelated_rows_preserved': True, 'historical_sessions_events_preserved': True,
              'revoked_sessions': active, 'preserved_resources': len(candidates), 'new_events': len(events),
              'target_fields_changed': ['role', 'company_id'] if user['role'] != 'supervisor' else ['company_id'],
              'idempotent': True, 'deployment_database_modified': False}
    if output:
        for name, value in [('conversion-before.json', before), ('conversion-after.json', after), ('conversion-verification.json', report)]:
            (output / name).write_text(json.dumps(value, indent=2, default=str) + '\n')
    return report
