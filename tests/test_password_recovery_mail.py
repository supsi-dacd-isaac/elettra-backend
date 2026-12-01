import base64
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from app.core.password_recovery_config import PasswordRecoverySettings, validate_recovery_secrets
from app.services.recovery_crypto import RecoveryError, seal, unseal, binding, matches
from app.services.recovery_mail import render_mail


def recovery_settings(**overrides):
    values=dict(enabled=True,mode='local',public_base_url='http://127.0.0.1:55558/elettra/',
        encryption_keys={'k1':base64.b64encode(bytes(range(32))).decode()},binding_keys={'b1':base64.b64encode(bytes(range(32,64))).decode()},
        active_encryption_key='k1',active_binding_key='b1')
    values.update(overrides)
    return PasswordRecoverySettings(**values)


def test_disabled_recovery_needs_no_mail_or_key_configuration():
    settings=PasswordRecoverySettings()
    assert not settings.enabled and not settings.encryption_keys


@pytest.mark.parametrize('mode',[None,'production','staging'])
def test_enabled_api_rejects_missing_or_mismatched_captcha_environment(mode):
    from app.core.password_recovery_config import validate_recovery_api
    config=SimpleNamespace(password_recovery=recovery_settings(),secret_key='separate-jwt-secret',security_audit=None,
                           turnstile=SimpleNamespace(mode=mode) if mode else None)
    with pytest.raises(RuntimeError,match='Turnstile'):validate_recovery_api(config)
    config.turnstile=SimpleNamespace(mode='local');validate_recovery_api(config)


@pytest.mark.parametrize('overrides',[
 {'active_encryption_key':'missing'}, {'encryption_keys':{'k1':'private-secret-canary'}},
 {'public_base_url':'https://evil.invalid/elettra/#token=secret'},
 {'public_base_url':'http://remote.invalid/elettra/'}, {'mode':'production'},
 {'mail':{'host':'remote.invalid'}}, {'mail':{'username':'user','password':'private-secret-canary'}},
])
def test_invalid_mode_link_and_key_configurations_fail_without_echoing_secrets(overrides):
    with pytest.raises(ValidationError) as exc:recovery_settings(**overrides)
    assert 'private-secret-canary' not in str(exc.value)


def test_keyrings_are_hidden_and_domain_separated():
    settings=recovery_settings()
    assert 'encryption_keys' not in settings.model_dump() and 'binding_keys' not in settings.model_dump()
    assert 'AAECA' not in repr(settings)
    with pytest.raises(ValidationError):recovery_settings(binding_keys={'b1':settings.encryption_keys['k1']})
    with pytest.raises(RuntimeError):validate_recovery_secrets(SimpleNamespace(password_recovery=settings,secret_key=settings.encryption_keys['k1'].get_secret_value(),security_audit=None))


def test_flat_dotenv_credentials_are_consumed_without_plaintext_model_extras():
    import json,yaml
    from pathlib import Path
    from app.core.config import Settings
    values=yaml.safe_load((Path(__file__).resolve().parents[1]/'config/elettra-config.image.yaml').read_text())
    values.update(PASSWORD_RECOVERY_ENCRYPTION_KEYS=json.dumps({'k1':base64.b64encode(bytes(range(32))).decode()}),
                  RECOVERY_SMTP_USERNAME='sender@example.invalid',RECOVERY_SMTP_PASSWORD='private-smtp-canary')
    settings=Settings(_env_file=None,**values)
    assert settings.password_recovery.mail.password.get_secret_value()=='private-smtp-canary'
    assert 'private-smtp-canary' not in settings.model_dump_json() and 'private-smtp-canary' not in repr(settings)
    assert not any(key.upper().startswith(('PASSWORD_RECOVERY_','RECOVERY_SMTP_')) for key in settings.model_extra)


def test_staging_requires_tls_and_local_secret_mail_config_is_not_accepted():
    settings=recovery_settings(mode='staging',public_base_url='https://elettra.example.invalid/elettra/',
        mail={'transport':'smtp','host':'smtp.example.invalid','port':587,'tls':'starttls','username':'elettra@supsi.ch','password':'private-smtp-canary'})
    assert 'private-smtp-canary' not in settings.model_dump_json()
    with pytest.raises(ValidationError):recovery_settings(mail={'transport':'mailpit','host':'mailpit','username':'sender','password':''})


@pytest.mark.parametrize('tamper',['cipher','nonce','id','purpose','key'])
def test_authenticated_envelopes_reject_corruption_or_context_swaps(tamper):
    settings=recovery_settings();row={'id':uuid4(),'purpose':'reset_link'}
    row.update(seal({'language':'it','email':'recipient@example.invalid'},row['id'],row['purpose'],settings))
    assert len(row['payload_ciphertext'])==4112
    if tamper=='cipher':row['payload_ciphertext']=bytes([row['payload_ciphertext'][0]^1])+row['payload_ciphertext'][1:]
    if tamper=='nonce':row['payload_nonce']=b'x'*12
    if tamper=='id':row['id']=uuid4()
    if tamper=='purpose':row['purpose']='password_changed_notice'
    if tamper=='key':row['encryption_key_version']='missing'
    with pytest.raises(RecoveryError):unseal(row,settings)


def test_unknown_and_known_requests_have_identical_envelope_sizes():
    settings=recovery_settings()
    for user in [None,str(uuid4())]:
        value=seal({'language':'it','user_id':user},uuid4(),'reset_link',settings)
        assert len(value['payload_ciphertext'])==4112 and len(value['payload_nonce'])==12


def test_binding_tracks_credentials_roles_and_agency_but_not_profile_name():
    settings=recovery_settings();user=dict(id=uuid4(),email='User@example.invalid',password_hash='hash',role='supervisor',company_id=None)
    payload={'user_id':str(user['id']),'binding_key_version':'b1','binding':binding(user,settings,'b1')}
    assert matches({**user,'full_name':'Renamed'},payload,settings)
    for field in ['email','password_hash','role','company_id']:
        assert not matches({**user,field:str(uuid4())},payload,settings)


@pytest.mark.parametrize('language',['it','en','fr','de'])
def test_multipart_mail_has_stable_message_id_and_confirmation_contains_no_link(language):
    from email import message_from_string
    settings=recovery_settings();row={'id':uuid4(),'purpose':'reset_link','expires_at':datetime.now(timezone.utc)+timedelta(minutes=15)}
    payload={'language':language,'email':'recipient@example.invalid','token':'private-token-canary'}
    message=message_from_string(render_mail(row,payload,settings))
    assert message.is_multipart() and message['Message-ID']==f'<elettra-recovery-{row["id"]}@supsi.ch>'
    assert message['Date'] is not None and message['Date']==message_from_string(render_mail(row,payload,settings))['Date']
    body=message.get_payload(0).get_payload(decode=True).decode()
    assert '#reset-password?token=private-token-canary' in body
    row['purpose']='password_changed_notice'
    assert 'private-token-canary' not in render_mail(row,payload,settings)
