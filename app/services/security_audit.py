"""Durable authentication/account events with bounded rejection sampling."""

import asyncio
from functools import lru_cache
import hashlib
import hmac
import json
import logging
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from sqlalchemy import select

from app.core.auth_attempts import AttemptLimit, PostgresAuthAttemptStore
from app.core.rate_limit import _client_address
from app.models import AuditEvents, GtfsAgencies


logger = logging.getLogger(__name__)
ACTIVITY_FIELDS = {
    'auth.login_succeeded': {'expires_at', 'captcha_verified'}, 'auth.logout': set(),
    'auth.session_revoked': {'reason'}, 'account.created': {'captcha_verified'},
    'account.updated': {'changed_fields'}, 'account.deleted': set(),
    'account.password_changed': set(), 'account.role_changed': {'previous_role', 'role'},
}


def request_id(request):
    if not hasattr(request.state, 'audit_request_id'):
        request.state.audit_request_id = uuid4()
    return request.state.audit_request_id


class SecurityAudit:
    def __init__(self, session_factory, settings):
        self.sessions = session_factory
        self.settings = settings
        self.store = PostgresAuthAttemptStore(session_factory, settings.hash_key.get_secret_value())
        self.failed = False
        self.failures = 0
        self.sampled = 0

    def note_failure(self):
        self.failed = True
        self.failures += 1
        logger.error('Security audit storage operation failed')

    def note_success(self):
        self.failed = False

    async def activity(self, db, request, user, action, *, metadata=None, session_id=None,
                       resource_type='user', resource_id=None, agency_name=None, actor=None, anonymous=False):
        try:
            await self._activity(db, request, user, action, metadata=metadata, session_id=session_id,
                                 resource_type=resource_type, resource_id=resource_id, agency_name=agency_name,
                                 actor=actor, anonymous=anonymous)
        except SQLAlchemyError:
            await db.rollback()
            self.note_failure()
            raise HTTPException(status_code=503, detail='Account audit storage is temporarily unavailable.') from None

    async def _activity(self, db, request, user, action, *, metadata, session_id,
                        resource_type, resource_id, agency_name, actor, anonymous):
        metadata = metadata or {}
        if action not in ACTIVITY_FIELDS or set(metadata) - ACTIVITY_FIELDS[action]:
            raise ValueError('Unsupported authentication activity metadata')
        if agency_name is None:
            agency_name = await db.scalar(select(GtfsAgencies.agency_name).where(GtfsAgencies.id == user.company_id))
        if not agency_name:
            raise ValueError('A verified agency is required for authentication activity')
        sid = session_id or getattr(request.state, 'auth_session_id', None)
        target = resource_id or user.id
        rid = request_id(request)
        actor = actor or user
        actor_agency = agency_name if actor.company_id == user.company_id else await db.scalar(
            select(GtfsAgencies.agency_name).where(GtfsAgencies.id == actor.company_id))
        event = AuditEvents(category='activity', action=action, outcome='succeeded', actor_kind='anonymous' if anonymous else 'user',
                            actor_user_id=None if anonymous else actor.id, actor_role=None if anonymous else actor.role,
                            actor_agency_id=None if anonymous else actor.company_id,
                            actor_agency_name=None if anonymous else actor_agency[:500], owner_user_id=user.id,
                            resource_agency_id=user.company_id, resource_agency_name=agency_name[:500],
                            resource_type=resource_type, resource_id=target, session_id=None if anonymous else sid,
                            request_id=rid, event_metadata=metadata,
                            deduplication_key=f'http:{rid}:{action}:{target}')
        db.add(event)
        await db.flush()

    def pseudonym(self, kind, value):
        data = json.dumps(['elettra-security-v1', self.settings.hash_key_version, kind, value], separators=(',', ':'))
        return hmac.new(self.settings.hash_key.get_secret_value().encode(), data.encode(), hashlib.sha256).hexdigest()

    async def rejected(self, request, exc, *, endpoint, subject=None, user=None):
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        code = detail.get('code')
        if exc.status_code == 429:
            action, reason = 'auth.rate_limited', 'request_quota_exceeded'
        elif code == 'captcha_unavailable':
            action, reason = 'auth.captcha_unavailable', code
        elif exc.status_code == 403 and isinstance(code, str) and code.startswith('captcha_'):
            action, reason = 'auth.captcha_rejected', code
        elif exc.status_code == 401 and endpoint == 'login':
            action, reason = 'auth.login_failed', 'invalid_credentials'
        elif exc.status_code == 403 and user is not None:
            action, reason = 'auth.authorization_denied', 'permission_denied'
        else:
            return
        try:
            await asyncio.wait_for(self._rejected(request, action, reason, endpoint, subject, user),
                                   self.settings.storage_timeout_seconds)
        except Exception:
            # Rejection remains a rejection; never echo SQL/DSN/input/provider data.
            self.note_failure()

    async def _rejected(self, request, action, reason, endpoint, subject, user):
        ip_hash = self.pseudonym('ip', _client_address(request))
        subject_hash = self.pseudonym('subject', subject.strip().casefold()) if subject is not None else None
        if user is None:
            scope = json.dumps([action, endpoint, subject_hash, ip_hash], separators=(',', ':'))
            retry = await self.store.consume_limits((
                AttemptLimit('security_audit_global', 'ip', self.settings.replica_id, 60, 60),
                AttemptLimit('security_audit_sample', 'pair', scope, 1, 60),
            ), cleanup_batch_size=64)
            if retry:
                self.sampled += 1
                return
        async with self.sessions() as db, db.begin():
            metadata = {'endpoint': endpoint}
            dimension = getattr(request.state, 'auth_rate_limit_dimension', None)
            if action == 'auth.rate_limited' and dimension in {'ip', 'account', 'pair'}:
                metadata['dimension'] = dimension
            agency_name = None
            if user is not None:
                agency_name = await db.scalar(select(GtfsAgencies.agency_name).where(GtfsAgencies.id == user.company_id))
                if not agency_name:
                    raise ValueError('Missing verified agency')
            db.add(AuditEvents(category='security', action=action,
                               outcome='failed' if action in {'auth.login_failed', 'auth.captcha_unavailable'} else 'denied',
                               actor_kind='user' if user is not None else 'anonymous',
                               actor_user_id=user.id if user is not None else None,
                               actor_role=user.role if user is not None else None,
                               actor_agency_id=user.company_id if user is not None else None,
                               actor_agency_name=agency_name[:500] if agency_name else None,
                               session_id=getattr(request.state, 'auth_session_id', None) if user is not None else None,
                               request_id=request_id(request), reason_code=reason,
                               subject_hash=subject_hash, ip_hash=ip_hash, hash_key_version=self.settings.hash_key_version,
                               event_metadata=metadata,
                               deduplication_key=f'rejected:{request_id(request)}:{action}'))
        self.note_success()


@lru_cache(maxsize=1)
def get_security_audit():
    from app.core.config import get_cached_settings
    from app.core.security_audit_config import validate_security_audit_configuration
    from app.database import AsyncSessionLocal
    settings = get_cached_settings()
    validate_security_audit_configuration(settings)
    return SecurityAudit(AsyncSessionLocal, settings.security_audit)
