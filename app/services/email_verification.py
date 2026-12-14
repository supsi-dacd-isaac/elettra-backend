"""Account verification transactions. Public requests never create a session."""
import asyncio
from datetime import timedelta
import hmac
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.auth import get_password_hash
from app.core.auth_attempts import AttemptLimit
from app.core.email_verification_config import EmailVerificationSettings
from app.core.rate_limit import _client_address
from app.models import (AuditEvents, EmailVerificationAccounts as Accounts, EmailVerificationJobs as Jobs,
                        EmailVerificationRequests as Requests, EmailVerificationTokens as Tokens,
                        GtfsAgencies, PersonalWorkspaces, Users)
from app.schemas.auth import validate_password_breach, validate_password_strength
from app.services.account_identity import lock_email, matching_account_ids
from app.services.recovery_worker import user_snapshot
from app.services.verification_crypto import (VerificationError, credential_binding, email_identity,
    proof_binding, proof_digest, seal_job, seal_request, unseal_request)


def error(status, code):
    return HTTPException(status, detail={'code': 'email_verification_' + code})


EMAIL_CHANGE_ATTEMPTS = 4


class VerificationLimiter:
    def __init__(self, store, registration=None, settings=None):
        self.store = store
        self.registration = registration
        self.settings = settings or EmailVerificationSettings()

    async def enforce(self, kind, request, subject):
        address = _client_address(request)
        policy = {
            'register': self.registration,
            'resend': self.settings.request_limits,
            'proof': self.settings.confirm_limits,
        }[kind]
        if policy is None:
            ip, account, pair, window = 30, 5, 5, 3600
        else:
            ip, account, pair, window = policy.ip_limit, policy.account_limit, policy.pair_limit, policy.window_seconds
        namespace = 'register' if kind == 'register' else 'verification_' + kind
        limits = [AttemptLimit(namespace, 'ip', address, ip, window),
                  AttemptLimit(namespace, 'account', subject, account, window),
                  AttemptLimit(namespace, 'pair', json.dumps([address, subject]), pair, window)]
        if kind == 'resend':
            limits.append(AttemptLimit('verification_cooldown', 'account', subject, 1, self.settings.request_cooldown_seconds))
        if kind == 'proof':
            limits.append(AttemptLimit('verification_attempts', 'account', 'global', self.settings.confirm_global_limit, 3600))
        await self.consume(limits)

    async def admit_email_change(self, request, user_id):
        policy = self.settings.request_limits
        limits = (
            AttemptLimit('verification_resend', 'ip', _client_address(request), policy.ip_limit, policy.window_seconds),
            AttemptLimit('email_change', 'account', str(user_id), EMAIL_CHANGE_ATTEMPTS, 3600),
        )
        try:
            retry, remaining = await asyncio.wait_for(self.store.consume_limits_with_remaining(limits), 5)
        except (SQLAlchemyError, TimeoutError):
            raise error(503, 'unavailable') from None
        request.state.email_change_remaining = remaining
        if retry:
            raise HTTPException(429, 'Too many requests', headers={'Retry-After': str(retry)})

    async def delivery(self, email, maximum=3):
        await self.consume([AttemptLimit('verification_delivery', 'account', email, maximum, 3600),
                            AttemptLimit('verification_total', 'account', 'global', self.settings.request_global_limit, 3600)])

    async def consume(self, limits):
        try:
            retry = await asyncio.wait_for(self.store.consume_limits(tuple(limits), cleanup_batch_size=64), 5)
        except (SQLAlchemyError, TimeoutError):
            raise error(503, 'unavailable') from None
        if type(retry) is not int or retry < 0:
            raise error(503, 'unavailable')
        if retry:
            raise HTTPException(429, 'Too many requests', headers={'Retry-After': str(min(retry, 3600))})


def values(row):
    return {col.name: getattr(row, col.name) for col in row.__table__.columns}


def identities(email, cfg):
    return [email_identity(email, cfg, version) for version in cfg.binding_keys]


async def enqueue_job(db, cfg, *, email, language, purpose, intent, created, expires,
                      kind='verification_link', user_id=None):
    job = uuid4()
    payload = {'email': email, 'language': language}
    if user_id:
        payload['user_id'] = str(user_id)
    await db.execute(insert(Jobs).values(id=job, purpose=purpose, delivery_kind=kind,
        request_id=intent.id if intent else None, request_created_at=intent.created_at if intent else created,
        created_at=created, expires_at=expires, **seal_job(payload, job, purpose, kind, cfg)))


async def request_link(db, cfg, email, language, *, name=None, agency=None, role='analyst',
                       purpose='registration', subject=None, resend=False):
    email = email.strip().casefold()
    await lock_email(db, email)
    now = await db.scalar(select(func.clock_timestamp()))
    expires = now + timedelta(hours=24)
    intent = None
    existing = await matching_account_ids(db, email)
    if existing and purpose == 'email_change':
        raise error(409, 'address_in_use')
    if not existing:
        if resend:
            intent = await db.scalar(select(Requests).where(Requests.purpose == 'registration',
                Requests.email_hash.in_(identities(email, cfg)), Requests.consumed_at.is_(None),
                Requests.invalidated_at.is_(None), Requests.expires_at > now).order_by(
                    Requests.created_at.desc(), Requests.id).limit(1))
        elif agency is None or await db.scalar(select(GtfsAgencies.id).where(GtfsAgencies.id == agency)):
            ident, version = uuid4(), cfg.active_binding_key
            snapshot = await user_snapshot(db, subject.id) if subject else None
            fields = dict(id=ident, purpose=purpose, agency_id=agency, requested_role=role,
                user_id=subject.id if purpose == 'email_change' else None,
                inviter_id=subject.id if purpose == 'invitation' else None,
                credential_binding=credential_binding(snapshot, cfg, version) if snapshot else None,
                binding_key_version=version, email_hash=email_identity(email, cfg, version),
                created_at=now, expires_at=expires,
                **seal_request({'email': email, 'language': language, **({'full_name': name} if name else {})},
                               ident, purpose, cfg))
            await db.execute(insert(Requests).values(**fields))
            intent = await db.get(Requests, ident)
    await enqueue_job(db, cfg, email=email, language=language, purpose=purpose, intent=intent,
                      created=now, expires=intent.expires_at if intent else expires)
    # The event and outbox commit together for eligible and ineligible requests.
    await db.execute(insert(AuditEvents).values(category='security',action='auth.verification_requested',
        outcome='succeeded',actor_kind='anonymous',event_metadata={},deduplication_key='verification:'+str(uuid4())))


async def read_proof(db, cfg, raw, purpose, *, lock=False):
    try:
        digest = proof_digest(raw)
    except VerificationError:
        raise error(400, 'invalid') from None
    row = (await db.execute(select(Tokens, Requests).join(Requests, Requests.id == Tokens.request_id)
        .where(Tokens.token_hash == digest, Tokens.purpose == purpose, Requests.purpose == purpose))).first()
    if row is None:
        raise error(400, 'invalid')
    token, intent = row
    if intent.consumed_at or intent.invalidated_at:
        raise error(400, 'invalid')
    payload = unseal_request(values(intent), cfg)
    if lock:
        await lock_email(db, payload['email'])
        if intent.user_id or intent.inviter_id:
            await db.scalar(select(Users.id).where(Users.id == (intent.user_id or intent.inviter_id)).with_for_update())
        await db.refresh(intent, with_for_update=True)
        await db.refresh(token, with_for_update=True)
    now = await db.scalar(select(func.clock_timestamp()))
    if (token.consumed_at or token.invalidated_at or intent.consumed_at or intent.invalidated_at
            or min(token.expires_at, intent.expires_at) <= now or token.binding_key_version != intent.binding_key_version
            or not hmac.compare_digest(token.credential_binding, proof_binding(values(intent), cfg, intent.binding_key_version))
            or not hmac.compare_digest(intent.email_hash, email_identity(payload['email'], cfg, intent.binding_key_version))
            or await matching_account_ids(db, payload['email'])):
        raise error(400, 'invalid')
    if intent.user_id or intent.inviter_id:
        snap = await user_snapshot(db, intent.user_id or intent.inviter_id)
        if (not snap or not hmac.compare_digest(intent.credential_binding, credential_binding(snap, cfg, intent.binding_key_version))
                or (purpose == 'invitation' and (snap['role'] != 'admin' or snap['company_id'] != intent.agency_id))):
            raise error(400, 'invalid')
    return token, intent, payload


async def password_hash(password, confirmation):
    if password != confirmation or '\0' in password or len(password.encode('utf-8', errors='replace')) > 72:
        raise error(422, 'validation')
    try:
        validate_password_strength(password)
        await asyncio.wait_for(validate_password_breach(password), 5)
        return await asyncio.to_thread(get_password_hash, password)
    except (ValueError, UnicodeError):
        raise error(422, 'validation') from None
    except TimeoutError:
        raise error(503, 'unavailable') from None


async def consume(db, cfg, token, intent, email, now):
    cleared = dict(payload_ciphertext=None, payload_nonce=None, encryption_key_version=None)
    await db.execute(update(Tokens).where(Tokens.id == token.id).values(consumed_at=now))
    await db.execute(update(Requests).where(Requests.id == intent.id).values(consumed_at=now, **cleared))
    await db.execute(update(Requests).where(Requests.email_hash.in_(identities(email, cfg)),
        Requests.id != intent.id, Requests.invalidated_at.is_(None), Requests.consumed_at.is_(None)
        ).values(invalidated_at=now, **cleared))


async def complete_account(db, cfg, data, request, audit, purpose):
    raw = data.token.get_secret_value()
    await read_proof(db, cfg, raw, purpose)
    await db.rollback()
    hashed = await password_hash(data.new_password.get_secret_value(), data.confirm_password.get_secret_value())
    token, intent, payload = await read_proof(db, cfg, raw, purpose, lock=True)
    if purpose == 'invitation' and data.company_id != intent.agency_id:
        raise error(422, 'validation')
    if not await db.scalar(select(GtfsAgencies.id).where(GtfsAgencies.id == data.company_id)):
        raise error(422, 'validation')
    now = await db.scalar(select(func.clock_timestamp()))
    if min(intent.expires_at, token.expires_at) <= now:
        raise error(400, 'invalid')
    user = Users(id=uuid4(), email=payload['email'], full_name=data.full_name, company_id=data.company_id,
                 password_hash=hashed, role=intent.requested_role)
    db.add(user)
    await db.flush()
    await db.execute(insert(Accounts).values(user_id=user.id, email=user.email, state='verified_active',
                                            recorded_at=now, verified_at=now))
    await db.execute(insert(PersonalWorkspaces).values(owner_user_id=user.id, agency_id=data.company_id))
    await consume(db, cfg, token, intent, user.email, now)
    await audit.activity(db, request, user, 'account.created', anonymous=True)


async def change_email(db, cfg, raw, request, audit):
    from app.services.auth_sessions import lock_user, revoke_sessions
    token, intent, payload = await read_proof(db, cfg, raw, 'email_change', lock=True)
    user = await lock_user(db, intent.user_id)
    previous = user.email
    now = await db.scalar(select(func.clock_timestamp()))
    user.email = payload['email']
    await db.flush()
    evidence = dict(email=user.email, state='verified_active', recorded_at=now, verified_at=now)
    await db.execute(pg_insert(Accounts).values(user_id=user.id, **evidence).on_conflict_do_update(
        index_elements=[Accounts.user_id], set_=evidence))
    await consume(db, cfg, token, intent, user.email, now)
    await db.execute(update(Requests).where(Requests.user_id == user.id, Requests.id != intent.id,
        Requests.invalidated_at.is_(None), Requests.consumed_at.is_(None)).values(invalidated_at=now,
        payload_ciphertext=None, payload_nonce=None, encryption_key_version=None))
    # The generation trigger also fences pre-change reset links and jobs. Only the
    # recovery service may mutate those tables; the verification role needs no grants.
    await revoke_sessions(db, user, request, audit, 'identity_changed', anonymous=True)
    await audit.activity(db, request, user, 'account.updated', anonymous=True, metadata={'changed_fields':['email']})
    await enqueue_job(db, cfg, email=previous, language=payload['language'], purpose='email_change',
        intent=intent, created=now, expires=intent.expires_at, kind='email_changed_notice', user_id=user.id)
