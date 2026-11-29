"""Global identity validation without DB, provider calls or deployment access."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from pydantic import ValidationError
import pytest

from app.schemas.auth import UserProfileRead, UserRegister, UserUpdate
from app.schemas.database import UsersCreate, UsersRead
from app.services.identity_agency import IdentityAgencyError, verified_identity_agency


@pytest.mark.asyncio
async def test_global_identity_never_looks_up_or_reuses_an_agency_hint():
    db=SimpleNamespace(scalar=AsyncMock(side_effect=AssertionError('Global agency lookup')))
    user=SimpleNamespace(role='supervisor',company_id=None)
    assert await verified_identity_agency(db,user,agency_name='Stale former affiliation')==(None,None)
    db.scalar.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('role',['admin','analyst','viewer','unknown'])
async def test_missing_ordinary_or_unknown_context_does_not_become_global(role):
    db=SimpleNamespace(scalar=AsyncMock())
    with pytest.raises(IdentityAgencyError):
        await verified_identity_agency(db,SimpleNamespace(role=role,company_id=None),agency_name='A hint is not an agency')
    db.scalar.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('name',[None,'','   ',False])
async def test_invalid_agency_label_is_refused(name):
    db=SimpleNamespace(scalar=AsyncMock(return_value=name))
    with pytest.raises(IdentityAgencyError):await verified_identity_agency(db,SimpleNamespace(role='analyst',company_id=uuid4()))


@pytest.mark.asyncio
@pytest.mark.parametrize('role',['admin','analyst','viewer','supervisor'])
async def test_real_affiliation_is_preserved_including_transitional_supervisors(role):
    agency=uuid4();db=SimpleNamespace(scalar=AsyncMock(return_value='Existing agency'))
    assert await verified_identity_agency(db,SimpleNamespace(role=role,company_id=agency))==(agency,'Existing agency')


@pytest.mark.parametrize('schema',[UsersRead,UserProfileRead])
@pytest.mark.parametrize('role',['admin','analyst','viewer','supervisor'])
def test_nullable_profile_agency_is_accepted_only_for_supervisor(schema,role):
    data=dict(id=uuid4(),company_id=None,email='identity@example.com',full_name='Identity',role=role,created_at=datetime.now(timezone.utc))
    if role=='supervisor':assert schema(**data).model_dump()['company_id'] is None
    else:
        with pytest.raises(ValidationError):schema(**data)
    data['company_id']=uuid4()
    assert schema(**data).company_id==data['company_id']
    del data['company_id']
    with pytest.raises(ValidationError):schema(**data)


@pytest.mark.parametrize('schema',[UserRegister,UsersCreate])
def test_public_and_agency_creation_still_require_an_agency(schema):
    data=dict(company_id=None,email='identity@example.com',full_name='Identity',password='Elettra-Unique_8Qz4!')
    if schema is UserRegister:data['captcha_token']='opaque-provider-token'
    with pytest.raises(ValidationError):schema(**data)


@pytest.mark.parametrize('payload',[{'company_id':None},{'company_id':str(uuid4())},{'role':'supervisor'},{'role':'admin'}])
def test_self_profile_does_not_expose_role_or_agency_edits(payload):
    with pytest.raises(ValidationError):UserUpdate(**payload)
