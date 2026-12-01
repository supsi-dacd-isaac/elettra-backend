"""Password-manager identity lookup using real, restricted recovery storage."""
import pytest
from fastapi import HTTPException
from app.services.recovery_crypto import token_digest
from test_supervision_schema_pg import database,seed_owner
from test_password_recovery_storage_pg import recovery,job,token
from test_password_recovery_api_pg import public_api
from test_password_recovery_confirm_pg import reset_api,confirm


async def context(x,proof,**extra):
    return await x.client.post('/auth/password-reset/context',json={'token':proof,**extra},
                               headers={'Authorization':'Bearer unrelated-session'})


@pytest.mark.asyncio
@pytest.mark.parametrize('role',['admin','analyst','viewer','supervisor'])
async def test_context_identifies_the_proof_owner_without_consuming_or_mutating(reset_api,role):
    x=reset_api
    await x.c.execute("UPDATE public.users SET role=$1,company_id=CASE WHEN $1='supervisor' THEN NULL ELSE company_id END WHERE id=$2",role,x.user)
    proof=await x.link()
    before=await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)
    token_before=await x.c.fetchrow('SELECT * FROM public.password_reset_tokens')
    for _ in range(2):
        r=await context(x,proof)
        assert r.status_code==200 and r.json()=={'email':x.email}
        assert r.headers['cache-control']=='no-store' and r.headers['referrer-policy']=='no-referrer'
        assert proof not in r.text
    assert await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)==before
    assert await x.c.fetchrow('SELECT * FROM public.password_reset_tokens')==token_before
    assert await x.c.fetchval('SELECT count(*) FROM public.auth_sessions')==0
    assert x.limits.enforce.call_args.args[0]=='confirm'
    assert x.limits.enforce.call_args.kwargs=={'subject':token_digest(proof).hex()}
    assert (await confirm(x,proof)).status_code==200
    assert (await context(x,proof)).status_code==400


@pytest.mark.asyncio
@pytest.mark.parametrize('scenario',['unknown','malformed','expired','consumed','invalidated','missing_binding_key','changed_email','changed_role','changed_agency','deleted_user'])
async def test_context_never_discloses_identity_for_unusable_proof(reset_api,scenario):
    x=reset_api
    if scenario=='expired':
        created=await x.c.fetchval("SELECT clock_timestamp()-interval '16 minutes'")
        mail=await job(x.c,x.user,created=created);proof='z'*43
        await token(x.c,x.user,mail,token_hash=token_digest(proof))
    else:
        proof=await x.link()
        if scenario=='unknown':proof='z'*43
        elif scenario=='malformed':proof='private-proof-canary'
        elif scenario=='consumed':assert (await confirm(x,proof)).status_code==200
        elif scenario=='invalidated':await x.c.execute('UPDATE public.password_reset_tokens SET invalidated_at=clock_timestamp()')
        elif scenario=='missing_binding_key':x.settings.binding_keys={}
        elif scenario=='changed_email':await x.c.execute("UPDATE public.users SET email='changed@example.com' WHERE id=$1",x.user)
        elif scenario=='changed_role':await x.c.execute("UPDATE public.users SET role='viewer' WHERE id=$1",x.user)
        elif scenario=='changed_agency':
            agency,_=await seed_owner(x.c)
            await x.c.execute('UPDATE public.users SET company_id=$1 WHERE id=$2',agency,x.user)
        elif scenario=='deleted_user':await x.c.execute('DELETE FROM public.users WHERE id=$1',x.user)
    before=await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)
    r=await context(x,proof)
    assert r.status_code==400 and r.json()['detail']['code']=='password_reset_invalid'
    assert x.email not in r.text and proof not in r.text
    assert await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)==before


@pytest.mark.asyncio
async def test_context_is_bounded_redacted_and_uses_confirmation_budget(reset_api):
    x=reset_api;proof=await x.link()
    r=await context(x,proof,user_id='private-user-canary')
    assert r.status_code==422 and 'private-' not in r.text
    r=await x.client.post('/auth/password-reset/context',content=b'x'*16385)
    assert r.status_code==413
    x.limits.enforce.side_effect=HTTPException(429,'Too many requests',headers={'Retry-After':'60'})
    r=await context(x,proof)
    assert r.status_code==429 and r.headers['retry-after']=='60' and x.email not in r.text
    assert await x.c.fetchval('SELECT consumed_at FROM public.password_reset_tokens') is None


@pytest.mark.asyncio
async def test_context_storage_failure_is_generic_and_preserves_account(reset_api):
    x=reset_api;proof=await x.link();before=await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)
    await x.c.execute('REVOKE SELECT ON public.password_reset_tokens FROM elettra_recovery_api')
    r=await context(x,proof)
    assert r.status_code==503 and r.json()['detail']['code']=='password_reset_unavailable'
    assert x.email not in r.text and proof not in r.text
    assert await x.c.fetchrow('SELECT * FROM public.users WHERE id=$1',x.user)==before
