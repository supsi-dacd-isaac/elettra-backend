"""Exercise the private SMTP protocol without any real network credentials."""
import io
import json
from types import SimpleNamespace
from unittest.mock import Mock
import smtplib
import ssl

import pytest
from scripts import send_recovery_mail as helper


@pytest.mark.parametrize('tls',['none','starttls','implicit'])
def test_smtp_transport_uses_verified_tls_and_private_stdin(monkeypatch,capsys,tls):
    smtp=Mock();smtp.__enter__=Mock(return_value=smtp);smtp.__exit__=Mock(return_value=False)
    smtp.sendmail.return_value={}
    factory=Mock(return_value=smtp)
    monkeypatch.setattr(helper.smtplib,'SMTP',factory);monkeypatch.setattr(helper.smtplib,'SMTP_SSL',factory)
    body=dict(host='mailpit',port=1025,tls=tls,sender='elettra@supsi.ch',recipient='private-user@example.com',
              message='private-message-token-canary',username='private-username',password='private-password',oauth_token=None)
    monkeypatch.setattr(helper.sys,'stdin',SimpleNamespace(buffer=io.BytesIO(json.dumps(body).encode())))
    assert helper.main()==0 and capsys.readouterr().out=='sent\n'
    assert factory.call_args.kwargs['timeout']==5
    if tls=='implicit':assert factory.call_args.kwargs['context'].verify_mode==ssl.CERT_REQUIRED
    if tls=='starttls':assert smtp.starttls.call_args.kwargs['context'].check_hostname
    smtp.login.assert_called_once_with('private-username','private-password')
    smtp.sendmail.assert_called_once_with('elettra@supsi.ch',['private-user@example.com'],b'private-message-token-canary',mail_options=[])


@pytest.mark.parametrize('error,expected',[
    (smtplib.SMTPResponseException(450,b'private-provider-canary'),'temporary'),
    (smtplib.SMTPResponseException(550,b'private-provider-canary'),'permanent'),
    (smtplib.SMTPRecipientsRefused({'private-person@example.com':(550,b'private-provider-canary')}),'permanent'),
    (ssl.SSLCertVerificationError('private-certificate-canary'),'permanent'),
    (TimeoutError('private-socket-canary'),'temporary'),
])
def test_provider_errors_never_print_private_diagnostics(monkeypatch,capsys,error,expected):
    monkeypatch.setattr(helper.smtplib,'SMTP',Mock(side_effect=error))
    monkeypatch.setattr(helper.sys,'stdin',SimpleNamespace(buffer=io.BytesIO(json.dumps({'tls':'none','host':'mailpit','port':1025}).encode())))
    assert helper.main()==1
    output=capsys.readouterr();assert output.out==expected+'\n' and output.err==''


@pytest.mark.parametrize('responses,expected', [([(235,b'')],'sent'), ([(334,b'private-provider-challenge'),(535,b'private-provider-canary')],'permanent')])
def test_oauth_challenge_is_completed_without_exposing_credentials(monkeypatch,capsys,responses,expected):
    smtp=Mock();smtp.__enter__=Mock(return_value=smtp);smtp.__exit__=Mock(return_value=False)
    smtp.sendmail.return_value={};smtp.docmd.side_effect=responses
    monkeypatch.setattr(helper.smtplib,'SMTP',Mock(return_value=smtp))
    body=dict(host='mailpit',port=1025,tls='none',sender='elettra@supsi.ch',recipient='recipient@example.com',message='private-message',username='sender@example.com',password=None,oauth_token='private-oauth-canary')
    monkeypatch.setattr(helper.sys,'stdin',SimpleNamespace(buffer=io.BytesIO(json.dumps(body).encode())))
    assert helper.main()==(0 if expected=='sent' else 1)
    assert capsys.readouterr().out==expected+'\n'
    if expected=='permanent':smtp.docmd.assert_called_with('')


def test_transport_messages_use_crlf_and_smtputf8_for_international_mailboxes():
    from datetime import datetime,timezone
    from uuid import uuid4
    from app.services.recovery_mail import render_mail
    from test_password_recovery_mail import recovery_settings
    row={'id':uuid4(),'purpose':'password_changed_notice','expires_at':datetime.now(timezone.utc)}
    message=render_mail(row,{'language':'it','email':'récovery@example.com'},recovery_settings())
    assert 'To: récovery@example.com\r\n' in message and '\n' not in message.replace('\r\n','')
