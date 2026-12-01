"""Private stdin protocol; no message, recipient or credential is logged."""
import base64
import json
import smtplib
import ssl
import sys


def main():
    try:
        data = json.loads(sys.stdin.buffer.read(65537))
        context = ssl.create_default_context()
        factory = smtplib.SMTP_SSL if data['tls'] == 'implicit' else smtplib.SMTP
        kwargs = {'timeout':5, 'local_hostname':'elettra.local'}
        if data['tls'] == 'implicit':
            kwargs['context'] = context
        with factory(data['host'], data['port'], **kwargs) as smtp:
            smtp.ehlo()
            if data['tls'] == 'starttls':
                smtp.starttls(context=context); smtp.ehlo()
            if data['oauth_token']:
                raw = f'user={data["username"]}\x01auth=Bearer {data["oauth_token"]}\x01\x01'
                status, _ = smtp.docmd('AUTH', 'XOAUTH2 ' + base64.b64encode(raw.encode()).decode())
                if status == 334:status, _ = smtp.docmd('')
                if status != 235:
                    raise smtplib.SMTPAuthenticationError(status,b'')
            elif data['password']:
                smtp.login(data['username'],data['password'])
            options=[] if data['recipient'].isascii() and data['sender'].isascii() else ['SMTPUTF8']
            rejected = smtp.sendmail(data['sender'],[data['recipient']],data['message'].encode(),mail_options=options)
            if rejected:
                raise smtplib.SMTPRecipientsRefused(rejected)
        print('sent'); return 0
    except (smtplib.SMTPNotSupportedError,ssl.SSLCertVerificationError):
        print('permanent')
    except smtplib.SMTPResponseException as exc:
        print('permanent' if 500 <= exc.smtp_code < 600 else 'temporary')
    except smtplib.SMTPRecipientsRefused as exc:
        print('permanent' if all(500 <= code < 600 for code, _ in exc.recipients.values()) else 'temporary')
    except Exception:
        print('temporary')
    return 1


if __name__ == '__main__':
    sys.exit(main())
