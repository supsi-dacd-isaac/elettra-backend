"""Typed public monitoring identities never turn missing agency data into global scope."""
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import ValidationError
import pytest

from app.schemas.supervision import EventSummary, SessionSummary, UserSummary

NOW = datetime.now(timezone.utc)


def user(**extra):
    return dict(id=uuid4(), email='visible@example.com', full_name='Visible', role='analyst',
                agency_id=uuid4(), agency_name='Agency', created_at=NOW,
                last_successful_login_at=None, last_seen_at=None, valid_session_count=0, **extra)


@pytest.mark.parametrize('role', ['admin', 'analyst', 'viewer'])
def test_only_a_supervisor_can_have_no_current_agency(role):
    data = user();data.update(role=role, agency_id=None, agency_name=None)
    with pytest.raises(ValidationError): UserSummary(**data)
    data['role'] = 'supervisor'
    assert UserSummary(**data).model_dump()['agency_scope'] == 'global'


@pytest.mark.parametrize('agency_id,name', [(None, 'Name'), (uuid4(), None), (uuid4(), '')])
def test_partial_identity_context_is_never_a_global_identity(agency_id, name):
    data = user();data.update(role='supervisor', agency_id=agency_id, agency_name=name)
    with pytest.raises(ValidationError): UserSummary(**data)


@pytest.mark.parametrize('role,with_agency,valid', [(None, True, True), ('supervisor', False, True),
    ('supervisor', True, False), (None, False, False), ('analyst', True, True), ('analyst', False, False), ('unknown', True, False)])
def test_login_scope_uses_immutable_role_and_agency_snapshots(role, with_agency, valid):
    data = dict(id=uuid4(), user_id=uuid4(), role_at_login=role,
                agency_id_at_login=uuid4() if with_agency else None,
                agency_name_at_login='Historical agency' if with_agency else None,
                created_at=NOW, expires_at=NOW, last_seen_at=NOW, ended_at=None, end_reason=None, status='valid')
    if valid:
        value = SessionSummary(**data).model_dump()
        assert value['role_at_login'] == role
        assert value['agency_scope_at_login'] == ('agency' if with_agency else 'global')
    else:
        with pytest.raises(ValidationError): SessionSummary(**data)


@pytest.mark.parametrize('kind,role,agency,scope', [('user','supervisor',None,'global'),
    ('user',None,None,'unknown'), ('user','analyst',None,'unknown'),
    ('user','supervisor',uuid4(),'agency'), ('system',None,None,'not_applicable'),
    ('anonymous',None,None,'not_applicable')])
def test_event_scope_never_infers_a_past_role_from_current_identity(kind, role, agency, scope):
    data = dict(id=uuid4(), occurred_at=NOW, recorded_at=NOW, category='activity', action='account.updated',
                outcome='succeeded', actor_kind=kind, actor_user_id=uuid4() if kind=='user' else None,
                actor_role=role, actor_agency_id=agency, actor_agency_name='Past agency' if agency else None,
                owner_user_id=None, resource_agency_id=None, resource_agency_name=None, resource_type=None,
                resource_id=None, session_id=None, request_id=None, operation_id=None, reason_code=None, metadata={})
    assert EventSummary(**data).model_dump()['actor_agency_scope'] == scope
