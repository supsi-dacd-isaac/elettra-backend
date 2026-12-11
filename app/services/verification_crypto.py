"""Verification-only envelope, identity and proof domains. No account mutation."""
import hashlib
import hmac
import json
import re
from uuid import UUID

from pydantic import EmailStr, TypeAdapter
from app.core.password_recovery_config import key_bytes
from app.services.recovery_crypto import RecoveryError, account_binding_fields, seal, unseal

REQUEST_NAMESPACE = 'elettra-email-request-v1'
JOB_NAMESPACE = 'elettra-email-job-v1'
EMAIL = TypeAdapter(EmailStr)


class VerificationError(RecoveryError):
    def __init__(self, code='email_verification_unavailable'):
        super().__init__(code)


def payload_values(payload, *, request=False, old_address_notice=False):
    allowed = {'email', 'language', 'full_name'} if request else {'email', 'language', 'user_id', 'token'}
    try:
        if not isinstance(payload, dict) or set(payload) - allowed or payload.get('language') not in {'en', 'de', 'fr', 'it'}:
            raise ValueError()
        try:
            address = str(EMAIL.validate_python(payload['email'])).strip().casefold()
        except ValueError:
            # A legacy login may have been a free-form identifier. Record an
            # undeliverable notification without retaining or emailing that value.
            if not old_address_notice or set(payload) != {'email', 'language', 'user_id'}:
                raise
            address = None
        if address is not None and len(address) > 254:
            raise ValueError()
        if 'full_name' in payload and (not isinstance(payload['full_name'], str) or not 1 <= len(payload['full_name']) <= 200):
            raise ValueError()
        if 'token' in payload and (not isinstance(payload['token'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', payload['token'])):
            raise ValueError()
        if 'user_id' in payload:
            if not isinstance(payload['user_id'], str):
                raise ValueError()
            UUID(payload['user_id'])
        return {**payload, 'email': address}
    except (ValueError, TypeError, KeyError):
        raise VerificationError() from None


def _key(settings, version):
    try:
        return key_bytes(settings.binding_keys[version])
    except (KeyError, ValueError):
        raise VerificationError() from None


def _mac(values, settings, version):
    return hmac.new(_key(settings, version), json.dumps(values, separators=(',', ':')).encode(), hashlib.sha256).digest()


def email_identity(email, settings, version):
    return _mac(['elettra-email-identity-v1', email.strip().casefold()], settings, version)


def credential_binding(user, settings, version):
    return _mac(['elettra-email-credential-v1', *account_binding_fields(user)], settings, version)


def proof_binding(request, settings, version):
    return _mac(['elettra-email-proof-binding-v1', str(request['id']), request['purpose'],
                 bytes(request['email_hash']).hex(), str(request['user_id']) if request['user_id'] else None,
                 str(request['inviter_id']) if request['inviter_id'] else None,
                 str(request['agency_id']) if request['agency_id'] else None, request['requested_role'],
                 bytes(request['credential_binding']).hex() if request['credential_binding'] else None,
                 request['binding_key_version'], request['created_at'].isoformat(), request['expires_at'].isoformat()], settings, version)


def proof_digest(token):
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        raise VerificationError()
    return hashlib.sha256(b'elettra-email-proof-v1\0' + token.encode('ascii')).digest()


def seal_request(payload, id, purpose, settings):
    try:
        return seal(payload_values(payload, request=True), id, purpose, settings, namespace=REQUEST_NAMESPACE)
    except (RecoveryError, KeyError, ValueError):
        raise VerificationError() from None


def unseal_request(row, settings):
    try:
        return payload_values(unseal(row, settings, namespace=REQUEST_NAMESPACE), request=True)
    except RecoveryError:
        raise VerificationError() from None


def seal_job(payload, id, purpose, kind, settings):
    try:
        return seal(payload_values(payload, old_address_notice=kind == 'email_changed_notice' and purpose == 'email_change'), id, purpose + ':' + kind, settings, namespace=JOB_NAMESPACE)
    except (RecoveryError, KeyError, ValueError):
        raise VerificationError() from None


def unseal_job(row, settings):
    try:
        context = {**row, 'purpose': row['purpose'] + ':' + row['delivery_kind']}
        return payload_values(unseal(context, settings, namespace=JOB_NAMESPACE),
            old_address_notice=row['delivery_kind'] == 'email_changed_notice' and row['purpose'] == 'email_change')
    except RecoveryError:
        raise VerificationError() from None
