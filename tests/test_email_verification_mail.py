"""Deterministic configuration/crypto/templates/CLI tests; no external mail."""
import base64
from datetime import datetime, timedelta, timezone
from email import message_from_string
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.email_verification_config import EmailVerificationSettings, validate_verification_secrets
from app.services.recovery_crypto import seal as recovery_seal, unseal as recovery_unseal, token_digest
from app.services.verification_crypto import (
    VerificationError, credential_binding, email_identity, proof_binding, proof_digest,
    seal_request, unseal_request, seal_job, unseal_job,
)
from app.services.verification_mail import render_mail


def verification_settings(**overrides):
    values = dict(enabled=True, mode='local', public_base_url='http://127.0.0.1:55558/elettra/',
                  encryption_keys={'v1': base64.b64encode(bytes(range(64, 96))).decode()},
                  binding_keys={'b1': base64.b64encode(bytes(range(96, 128))).decode()},
                  active_encryption_key='v1', active_binding_key='b1')
    values.update(overrides)
    return EmailVerificationSettings(**values)


def mail_row(purpose='registration', kind='verification_link'):
    created = datetime.now(timezone.utc)
    return dict(id=uuid4(), purpose=purpose, delivery_kind=kind, created_at=created, expires_at=created+timedelta(hours=24))


def test_mail_defaults_do_not_enable_public_or_worker_features():
    config = EmailVerificationSettings()
    assert not config.enabled and not config.encryption_keys
    assert config.worker_database_url is config.maintenance_database_url is None


@pytest.mark.parametrize('overrides', [
    {'active_encryption_key': 'missing'}, {'binding_keys': {'b1': 'private-key-canary'}},
    {'mode': 'staging'}, {'public_base_url': 'http://remote.example.com/elettra/'},
    {'public_base_url': 'https://example.com/elettra/#token=private-key-canary'},
    {'mail': {'transport': 'mailpit', 'host': 'remote.example.com'}},
    {'mail': {'username': 'account', 'password': 'private-password-canary'}},
])
def test_invalid_enabled_settings_are_redacted(overrides):
    with pytest.raises(ValidationError) as error:
        verification_settings(**overrides)
    assert 'private-key-canary' not in str(error.value)
    assert 'private-password-canary' not in str(error.value)


def test_private_flat_credentials_are_consumed_and_verification_is_independent():
    import yaml
    from app.core.config import Settings
    values = yaml.safe_load((Path(__file__).resolve().parents[1]/'config/elettra-config.image.yaml').read_text())
    values.update(EMAIL_VERIFICATION_ENABLED=True, EMAIL_VERIFICATION_MODE='local',
                  EMAIL_VERIFICATION_PUBLIC_BASE_URL='http://127.0.0.1:55558/elettra/',
                  EMAIL_VERIFICATION_ENCRYPTION_KEYS=json.dumps({'v1': base64.b64encode(bytes(range(64,96))).decode()}),
                  EMAIL_VERIFICATION_BINDING_KEYS=json.dumps({'b1': base64.b64encode(bytes(range(96,128))).decode()}),
                  EMAIL_VERIFICATION_ACTIVE_ENCRYPTION_KEY='v1', EMAIL_VERIFICATION_ACTIVE_BINDING_KEY='b1',
                  EMAIL_VERIFICATION_WORKER_DATABASE_URL='postgresql://worker:private-dsn-canary@db/test',
                  EMAIL_VERIFICATION_MAINTENANCE_DATABASE_URL='postgresql://cleanup:private-dsn-canary@db/test')
    root = Settings(_env_file=None, **values)
    assert root.email_verification.enabled and not root.password_recovery.enabled
    assert root.email_verification.worker_database_url.get_secret_value().startswith('postgresql://worker:')
    assert 'private-dsn-canary' not in root.model_dump_json() and 'private-dsn-canary' not in repr(root)
    assert not any(key.upper().startswith(('EMAIL_VERIFICATION_', 'VERIFICATION_SMTP_')) for key in root.model_extra)


def test_worker_settings_require_no_cloudflare_secret_but_keys_are_separate():
    config = verification_settings()
    root = SimpleNamespace(email_verification=config, password_recovery=None, secret_key='unrelated-auth-secret', security_audit=None)
    validate_verification_secrets(root)
    root.secret_key = config.encryption_keys['v1'].get_secret_value()
    with pytest.raises(ValueError): validate_verification_secrets(root)
    root.secret_key = 'unrelated-auth-secret'
    root.password_recovery = config
    with pytest.raises(ValueError, match='separate'): validate_verification_secrets(root)


@pytest.mark.parametrize('mode', ['staging', 'production'])
@pytest.mark.parametrize('tls', ['starttls', 'implicit'])
def test_real_mail_modes_require_https_and_verified_smtp(mode, tls):
    config = verification_settings(mode=mode, public_base_url='https://app.example.com/elettra/',
        mail={'transport':'smtp', 'host':'smtp.example.com', 'port':587, 'tls':tls, 'username':'user', 'password':'private-smtp-canary'})
    assert 'private-smtp-canary' not in config.model_dump_json() and 'private-smtp-canary' not in repr(config)


def test_staging_http_email_links_use_the_explicit_destination(monkeypatch):
    from app.services.recovery_mail import render_mail as render_recovery
    from test_password_recovery_mail import recovery_settings

    url = 'http://frontend.example:55558/elettra/'
    monkeypatch.setenv('ELETTRA_DEPLOYMENT_ENV', 'staging')
    monkeypatch.setenv('ELETTRA_STAGING_HTTP_BASE_URL', url)
    mail = dict(transport='smtp', host='smtp.example.com', port=587, tls='starttls',
                username='test', password='synthetic')
    payload = dict(email='test@example.com', language='it', token='A' * 43)
    for factory, render, purpose, route in (
        (verification_settings, render_mail, 'email_change', 'confirm-email-change'),
        (recovery_settings, render_recovery, 'reset_link', 'reset-password'),
    ):
        options = dict(mode='staging', public_base_url=url, mail=mail)
        message = message_from_string(render(mail_row(purpose), payload, factory(**options)))
        for part in message.get_payload():
            assert url + '#' + route + '?token=' + payload['token'] in part.get_payload(decode=True).decode()
        with pytest.raises(ValidationError):
            factory(**{**options, 'public_base_url': url + 'nested/elettra/'})
        with pytest.raises(ValidationError):
            factory(**{**options, 'mail': {**mail, 'tls': 'none'}})
        with monkeypatch.context() as production:
            production.setenv('ELETTRA_DEPLOYMENT_ENV', 'production')
            with pytest.raises(ValidationError):
                factory(**options)


@pytest.mark.parametrize('tamper', ['cipher', 'nonce', 'id', 'purpose', 'kind', 'key'])
def test_job_envelopes_bind_id_purpose_kind_and_keys(tamper):
    config=verification_settings();row=mail_row()
    row.update(seal_job({'email':'person@example.com','language':'it'},row['id'],row['purpose'],row['delivery_kind'],config))
    assert len(row['payload_ciphertext']) == 4112
    if tamper=='cipher': row['payload_ciphertext']=b'x'*4112
    if tamper=='nonce': row['payload_nonce']=b'n'*12
    if tamper=='id': row['id']=uuid4()
    if tamper=='purpose': row['purpose']='invitation'
    if tamper=='kind': row['delivery_kind']='email_changed_notice'
    if tamper=='key': row['encryption_key_version']='missing'
    with pytest.raises(VerificationError): unseal_job(row,config)


def test_request_job_and_reset_domains_cannot_exchange_envelopes_or_proofs():
    config=verification_settings();row=mail_row();payload={'email':'person@example.com','language':'it'}
    request={**row,**seal_request(payload,row['id'],row['purpose'],config)}
    assert unseal_request(request,config)==payload
    with pytest.raises(VerificationError): unseal_job(request,config)
    job={**row,**seal_job(payload,row['id'],row['purpose'],row['delivery_kind'],config)}
    with pytest.raises(VerificationError): unseal_request(job,config)
    with pytest.raises(Exception): recovery_unseal(job,config)
    reset={**row,**recovery_seal(payload,row['id'],row['purpose'],config)}
    with pytest.raises(VerificationError): unseal_request(reset,config)
    token='A'*43
    assert proof_digest(token)!=token_digest(token)
    assert email_identity('Person+one@example.com',config,'b1')!=email_identity('Person+two@example.com',config,'b1')
    assert email_identity(' PERSON@example.com ',config,'b1')==email_identity('person@example.com',config,'b1')


@pytest.mark.parametrize('extra', [{'password':'private-password-canary'}, {'callback_url':'https://evil.example.com'}, {'sender':'forged@example.com'}, {'token':'bad token'}])
def test_payload_helpers_reject_credentials_callbacks_and_malformed_proofs(extra):
    config=verification_settings();payload={'email':'person@example.com','language':'en',**extra}
    with pytest.raises(VerificationError): seal_request(payload,uuid4(),'registration',config)
    with pytest.raises(VerificationError): seal_job(payload,uuid4(),'registration','verification_link',config)


@pytest.mark.parametrize('identity', [None, 123, uuid4(), {}, 'malformed'])
def test_job_identity_requires_an_explicit_uuid_string(identity):
    with pytest.raises(VerificationError):
        seal_job({'email':'person@example.com','language':'en','user_id':identity},uuid4(),'email_change','email_changed_notice',verification_settings())


def test_rotation_reads_retained_encryption_keys_and_fails_closed_after_removal():
    config=verification_settings();row=mail_row()
    row.update(seal_job({'email':'person@example.com','language':'en'},row['id'],row['purpose'],row['delivery_kind'],config))
    config.encryption_keys['v2']=type(config.encryption_keys['v1'])(base64.b64encode(bytes(range(128,160))).decode())
    config.active_encryption_key='v2'
    assert unseal_job(row,config)['email']=='person@example.com'
    del config.encryption_keys['v1']
    with pytest.raises(VerificationError):unseal_job(row,config)


@pytest.mark.asyncio
async def test_verification_uses_the_private_shared_smtp_boundary(monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import verification_mail
    sender=AsyncMock()
    monkeypatch.setattr(verification_mail,'send_rendered_mail',sender)
    config=verification_settings();row=mail_row()
    await verification_mail.send_mail(row,{'email':'person@example.com','language':'it','token':'A'*43},config)
    rendered,recipient,settings=sender.call_args.args
    assert recipient=='person@example.com' and settings is config
    assert '#verify-email?token='+'A'*43 in message_from_string(rendered).get_payload(0).get_payload(decode=True).decode()


@pytest.mark.parametrize('language', ['en','it','fr','de'])
@pytest.mark.parametrize('purpose,route', [('registration','verify-email'),('email_change','confirm-email-change'),('invitation','accept-invitation')])
def test_four_language_multipart_messages_have_stable_identity_and_fragment_links(language,purpose,route):
    config=verification_settings();row=mail_row(purpose);payload={'email':'person@example.com','language':language,'token':'A'*43}
    message=message_from_string(render_mail(row,payload,config))
    text=message.get_payload(0).get_payload(decode=True).decode()
    html=message.get_payload(1).get_payload(decode=True).decode()
    assert message.is_multipart() and '#'+route+'?token='+'A'*43 in text
    assert '#'+route+'?token='+'A'*43 in html
    assert row['expires_at'].isoformat() in text and message['Date']
    assert message['Message-ID']==message_from_string(render_mail(row,payload,config))['Message-ID']
    assert message['Date']==message_from_string(render_mail(row,payload,config))['Date']
    assert '#reset-password' not in text


@pytest.mark.parametrize('language', ['en','it','fr','de'])
def test_old_address_notice_contains_no_proof_or_new_address(language):
    config=verification_settings();row=mail_row('email_change','email_changed_notice')
    rendered=render_mail(row,{'email':'old@example.com','language':language,'user_id':str(uuid4())},config)
    assert 'token=' not in rendered and '#verify-email' not in rendered
    with pytest.raises(VerificationError):render_mail(row,{'email':'old@example.com','language':language,'token':'A'*43},config)


def test_cli_requires_explicit_service_identity_and_never_falls_back_to_api(monkeypatch,caplog):
    from scripts import email_verification_worker as command
    monkeypatch.delenv('EMAIL_VERIFICATION_WORKER_DATABASE_URL',raising=False)
    monkeypatch.setenv('DATABASE_URL','private-api-dsn-canary')
    assert command.main(['--once'])==1
    assert 'private-api-dsn-canary' not in caplog.text


@pytest.mark.parametrize('args', [['--apply'],['--once','--status'],['--cleanup','--batch-size','0']])
def test_cli_rejects_ambiguous_or_unbounded_actions(args):
    from scripts import email_verification_worker as command
    with pytest.raises(SystemExit) as error:command.main(args)
    assert error.value.code==2
