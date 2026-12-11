"""Secret-bearing values stay in memory or fixed-size authenticated envelopes."""
import hashlib
import hmac
import json
import secrets
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from app.core.password_recovery_config import key_bytes


class RecoveryError(Exception):
    def __init__(self, code='password_reset_unavailable'):
        self.code = code
        super().__init__(code)


def account_binding_fields(user):
    """Version 1 uses the stored account affiliation, never an active workspace.

    Keeping the wire order preserves prepared jobs and outstanding proofs.
    """
    return [str(user['id']), user['email'].strip().casefold(), user['password_hash'],
            user['role'], str(user['company_id']) if user['company_id'] else None,
            user.get('recovery_generation', 0)]


def binding(user, settings, version):
    if version not in settings.binding_keys:
        raise RecoveryError()
    values = ['elettra-password-recovery-binding-v1', *account_binding_fields(user)]
    return hmac.new(key_bytes(settings.binding_keys[version]), json.dumps(values, separators=(',', ':')).encode(), hashlib.sha256).hexdigest()


def matches(user, payload, settings):
    try:
        return user is not None and str(user['id']) == payload['user_id'] and hmac.compare_digest(
            binding(user, settings, payload['binding_key_version']), payload['binding'])
    except (KeyError, TypeError, ValueError, RecoveryError):
        return False


def seal(payload, id, purpose, settings, *, namespace="elettra-recovery-v1"):
    raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
    if len(raw) > 4092:
        raise RecoveryError()
    version = settings.active_encryption_key
    nonce = secrets.token_bytes(12)
    plain = len(raw).to_bytes(4, 'big') + raw + secrets.token_bytes(4092-len(raw))
    aad = f'{namespace}:{id}:{purpose}'.encode()
    return {'payload_ciphertext': AESGCM(key_bytes(settings.encryption_keys[version])).encrypt(nonce, plain, aad),
            'payload_nonce': nonce, 'encryption_key_version': version}


def unseal(row, settings, *, namespace="elettra-recovery-v1"):
    try:
        version = row['encryption_key_version']
        aad = f'{namespace}:{row["id"]}:{row["purpose"]}'.encode()
        plain = AESGCM(key_bytes(settings.encryption_keys[version])).decrypt(row['payload_nonce'], row['payload_ciphertext'], aad)
        length = int.from_bytes(plain[:4], 'big')
        if len(plain) != 4096 or not 1 <= length <= 4092:
            raise ValueError()
        value = json.loads(plain[4:4+length])
        if not isinstance(value, dict) or value.get('language') not in {'en','it','fr','de'}:
            raise ValueError()
        return value
    except Exception:
        raise RecoveryError() from None


def token_digest(token):
    return hashlib.sha256(token.encode('ascii')).digest()
