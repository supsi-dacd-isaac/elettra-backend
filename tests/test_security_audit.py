from types import SimpleNamespace

from pydantic import ValidationError
import pytest

from app.core.security_audit_config import SecurityAuditSettings, validate_security_audit_configuration
from pathlib import Path


@pytest.mark.parametrize('key', ['short', '', 'CHANGE_ME_placeholder_key_over_32_characters'])
def test_weak_audit_key_is_rejected_without_disclosing_it(key):
    with pytest.raises(ValidationError) as failure:
        SecurityAuditSettings(hash_key=key, hash_key_version='v1')
    if key:
        assert f"input_value='{key}'" not in str(failure.value)


def test_audit_key_is_not_dumped_or_printed():
    key = 'audit-key-canary-that-is-longer-than-32-characters'
    settings = SecurityAuditSettings(hash_key=key, hash_key_version='v1')
    assert key not in repr(settings)
    assert 'hash_key' not in settings.model_dump()


def test_runtime_requires_distinct_configured_secrets():
    key = 'audit-key-canary-that-is-longer-than-32-characters'
    with pytest.raises(RuntimeError, match='Configure AUDIT'):
        validate_security_audit_configuration(SimpleNamespace(security_audit=None, secret_key='different'))
    audit = SecurityAuditSettings(hash_key=key, hash_key_version='v1')
    with pytest.raises(RuntimeError, match='different'):
        validate_security_audit_configuration(SimpleNamespace(security_audit=audit, secret_key=key))


def test_dotenv_key_is_consumed_as_secret_and_never_retained_in_model_extra(tmp_path, monkeypatch):
    from app.core.config import get_settings
    image_config = Path(__file__).resolve().parents[1] / 'config/elettra-config.image.yaml'
    key = 'dotenv-audit-key-canary-longer-than-32-characters'
    (tmp_path / '.env').write_text(f'AUDIT_HASH_KEY={key}\nAUDIT_HASH_KEY_VERSION=dotenv-v1\n')
    for name in ('AUDIT_HASH_KEY', 'AUDIT_HASH_KEY_VERSION'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('ELETTRA_CONFIG_FILE', str(image_config))
    monkeypatch.chdir(tmp_path)
    settings = get_settings()
    assert settings.security_audit.hash_key.get_secret_value() == key
    assert key not in repr(settings)
    assert key not in settings.model_dump_json()
    assert 'audit_hash_key' not in settings.model_extra
