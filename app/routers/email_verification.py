"""Explicit mailbox proof for public and authenticated account operations."""
import hashlib
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field, StringConstraints
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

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
                return await inner(request)
            except (SQLAlchemyError, VerificationError) as exc:
                conflict = isinstance(exc, IntegrityError) and getattr(exc.orig, 'sqlstate', None) == '23505'
                error = service.error(400, 'invalid') if conflict else service.error(503, 'unavailable')
                return JSONResponse({'detail': error.detail}, status_code=error.status_code,
                    headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})
        return handle


router = APIRouter(route_class=VerificationRoute)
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
    if not cfg.enabled or not root.personal_workspaces_enabled or getattr(root.turnstile, 'mode', None) != cfg.mode:
        raise service.error(503, 'unavailable')
    return cfg


def accepting(cfg=Depends(config)):
    if not cfg.accept_requests:
        raise service.error(503, 'unavailable')
    return cfg


def limiter():
    return service.VerificationLimiter(auth.get_auth_attempt_store())


@router.get('/email-verification/config')
async def availability():
    try:
        cfg = config()
    except HTTPException:
        return dict(registration_enabled=False, resend_enabled=False, confirmation_enabled=False)
    return dict(registration_enabled=cfg.accept_requests, resend_enabled=cfg.accept_requests, confirmation_enabled=True)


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
