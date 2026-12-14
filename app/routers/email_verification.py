"""Explicit mailbox proof for public and authenticated account operations."""
import hashlib
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, StringConstraints
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.auth import get_current_user, require_admin, verify_password
from app.core.workspaces import administrative_agency
from app.services.auth_sessions import lock_user
from app.core.config import get_cached_settings
from app.core.turnstile import TurnstileVerificationError
from app.database import get_async_session
from app.routers import auth
from app.routers.password_recovery import RecoveryConfirm, RecoveryProof, RecoveryRequest, RecoveryRoute
from app.services import email_verification as service
from app.services.security_audit import get_security_audit
from app.services.verification_crypto import VerificationError


class VerificationRoute(RecoveryRoute):
    validation_code = 'email_verification_validation'

    def get_route_handler(self):
        inner = super().get_route_handler()
        async def handle(request):
            try:
                response = await inner(request)
                if request.method == 'POST' and request.url.path.endswith(('/context', '/confirm')) and response.status_code == 400:
                    # Avoid an account lookup, raw proof or session identity in the rejection signal.
                    await request.state.verification_audit.verification_rejected(request)
            except (SQLAlchemyError, VerificationError) as exc:
                conflict = isinstance(exc, IntegrityError) and getattr(exc.orig, 'sqlstate', None) == '23505'
                error = service.error(400, 'invalid') if conflict else service.error(503, 'unavailable')
                response = JSONResponse({'detail': error.detail}, status_code=error.status_code,
                    headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})
            remaining = getattr(request.state, 'email_change_remaining', None)
            if remaining is not None:
                response.headers['X-Email-Change-Attempts-Remaining'] = str(remaining)
            return response
        return handle


def bind_audit(request: Request, audit=Depends(get_security_audit)):
    request.state.verification_audit = audit


router = APIRouter(route_class=VerificationRoute, dependencies=[Depends(bind_audit)])
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Registration(RecoveryRequest):
    full_name: Name
    company_id: UUID


class Completion(RecoveryConfirm):
    full_name: Name
    company_id: UUID


def config():
    root = get_cached_settings()
    cfg = root.email_verification
    if not cfg.enabled or not root.personal_workspaces_enabled:
        raise service.error(503, 'unavailable')
    return cfg


def accepting(cfg=Depends(config)):
    if not cfg.accept_requests or getattr(get_cached_settings().turnstile, 'mode', None) != cfg.mode:
        raise service.error(503, 'unavailable')
    return cfg


def limiter():
    return service.VerificationLimiter(auth.get_auth_attempt_store(), auth.settings.auth_counters.registration,
                                       get_cached_settings().email_verification)


@router.get('/email-verification/config')
async def availability():
    try:
        cfg = config()
    except HTTPException:
        return dict(registration_enabled=False, resend_enabled=False, confirmation_enabled=False)
    enabled = cfg.accept_requests and getattr(get_cached_settings().turnstile, 'mode', None) == cfg.mode
    return dict(registration_enabled=enabled, resend_enabled=enabled, confirmation_enabled=True)


async def admit(body, request, kind, limits, captcha, audit):
    email = str(body.email).strip().casefold()
    try:
        await limits.enforce(kind, request, email)
        try:
            await captcha.verify(body.captcha_token.get_secret_value(),
                                action='register' if kind == 'register' else 'email_verification_request')
        except TurnstileVerificationError as exc:
            raise HTTPException(503 if exc.code == 'captcha_unavailable' else 403,
                                detail={'code': exc.code}) from None
        await limits.delivery(email)
    except HTTPException as exc:
        await audit.rejected(request, exc, endpoint='register', subject=email)
        raise
    return email


@router.post('/register', status_code=202)
async def register(body: Registration, request: Request, cfg=Depends(accepting), limits=Depends(limiter),
                   captcha=Depends(auth.get_turnstile_verifier), db=Depends(get_async_session),
                   audit=Depends(get_security_audit)):
    email = await admit(body, request, 'register', limits, captcha, audit)
    await service.request_link(db, cfg, email, body.language, name=body.full_name, agency=body.company_id)
    await db.commit()
    return {'status': 'accepted'}


async def admit_proof(body, request, limits):
    raw = body.token.get_secret_value()
    await limits.enforce('proof', request, hashlib.sha256(raw.encode('utf-8', errors='replace')).hexdigest())
    return raw


async def context(body, request, cfg, limits, db, purpose):
    raw = await admit_proof(body, request, limits)
    _, intent, payload = await service.read_proof(db, cfg, raw, purpose)
    if purpose == 'email_change':
        return {'email': payload['email']}
    return {'email': payload['email'], 'full_name': payload.get('full_name', ''), 'company_id': intent.agency_id}


@router.post('/email-verification/context')
async def registration_context(body: RecoveryProof, request: Request, cfg=Depends(config),
                               limits=Depends(limiter), db=Depends(get_async_session)):
    return await context(body, request, cfg, limits, db, 'registration')


async def complete(body, request, cfg, limits, db, audit, purpose):
    await admit_proof(body, request, limits)
    await service.complete_account(db, cfg, body, request, audit, purpose)
    await db.commit()
    return {'status': 'completed'}


@router.post('/email-verification/confirm')
async def confirmation(body: Completion, request: Request, cfg=Depends(config), limits=Depends(limiter),
                       db=Depends(get_async_session), audit=Depends(get_security_audit)):
    return await complete(body, request, cfg, limits, db, audit, 'registration')


class ChangeRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    email: EmailStr = Field(max_length=254)
    current_password: SecretStr = Field(min_length=1, max_length=1024, repr=False, exclude=True)
    language: Literal['en','it','fr','de'] = 'en'


class Invitation(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    email: EmailStr = Field(max_length=254)
    full_name: Name
    company_id: UUID
    role: Literal['analyst','viewer','admin'] = 'analyst'
    language: Literal['en','it','fr','de'] = 'en'


@router.post('/email-verification/resend', status_code=202)
async def resend(body: RecoveryRequest, request: Request, cfg=Depends(accepting), limits=Depends(limiter),
                 captcha=Depends(auth.get_turnstile_verifier), db=Depends(get_async_session), audit=Depends(get_security_audit)):
    email = await admit(body, request, 'resend', limits, captcha, audit)
    await service.request_link(db, cfg, email, body.language, resend=True)
    await db.commit()
    return {'status': 'accepted'}


@router.post('/email-change/request', status_code=202)
async def change_request(body: ChangeRequest, request: Request, user=Depends(get_current_user),
                         cfg=Depends(accepting), limits=Depends(limiter), db=Depends(get_async_session)):
    await limits.admit_email_change(request, user.id)
    email = str(body.email).strip().casefold()
    await service.lock_email(db, email)
    user = await lock_user(db, user.id)
    if not verify_password(body.current_password.get_secret_value(), user.password_hash):
        raise service.error(403, 'reauthentication')
    await service.request_link(db, cfg, email, body.language, purpose='email_change', role=None, subject=user)
    # Charge the outbound quota only for a queued message, before it is committed.
    await limits.delivery(email, maximum=service.EMAIL_CHANGE_ATTEMPTS)
    await db.commit()
    return {'status': 'accepted'}


@router.post('/email-change/context')
async def change_context(body: RecoveryProof, request: Request, cfg=Depends(config), limits=Depends(limiter),
                         db=Depends(get_async_session)):
    return await context(body, request, cfg, limits, db, 'email_change')


@router.post('/email-change/confirm')
async def change_confirmation(body: RecoveryProof, request: Request, cfg=Depends(config), limits=Depends(limiter),
                              db=Depends(get_async_session), audit=Depends(get_security_audit)):
    raw = await admit_proof(body, request, limits)
    await service.change_email(db, cfg, raw, request, audit)
    await db.commit()
    return {'status': 'completed'}


@router.post('/invitation/context')
async def invitation_context(body: RecoveryProof, request: Request, cfg=Depends(config), limits=Depends(limiter),
                             db=Depends(get_async_session)):
    return await context(body, request, cfg, limits, db, 'invitation')


@router.post('/invitation/confirm')
async def accept_invitation(body: Completion, request: Request, cfg=Depends(config), limits=Depends(limiter),
                            db=Depends(get_async_session), audit=Depends(get_security_audit)):
    return await complete(body, request, cfg, limits, db, audit, 'invitation')


invitations = APIRouter(route_class=VerificationRoute)


@invitations.post('/users/', status_code=202)
async def invite(body: Invitation, request: Request, admin=Depends(require_admin), cfg=Depends(accepting),
                 limits=Depends(limiter), db=Depends(get_async_session)):
    email = str(body.email).strip().casefold()
    await service.lock_email(db, email)
    admin = await lock_user(db, admin.id)
    if administrative_agency(admin) != body.company_id:
        raise HTTPException(403, 'Administrative agency scope required')
    await limits.enforce('resend', request, email)
    await limits.delivery(email)
    await service.request_link(db, cfg, email, body.language, name=body.full_name, agency=body.company_id,
                               role=body.role, purpose='invitation', subject=admin)
    await db.commit()
    return {'status': 'accepted'}
