"""Four-language mail templates and a killable, bounded SMTP subprocess."""
import asyncio
from email.message import EmailMessage
from email.policy import SMTP,SMTPUTF8
from email.utils import format_datetime
from datetime import timedelta
from html import escape
import json
import sys

from app.services.recovery_crypto import RecoveryError

TEXT = {
 'en': ('Reset your Elettra password', 'Choose a new password', 'This link expires at', 'If you did not request this email, you can ignore it.', 'Elettra password updated', 'Your password has been changed. Sign in normally with your new password. If this was not you, contact your administrator.'),
 'it': ('Reimposta la password Elettra', 'Scegli una nuova password', 'Questo link scade alle', 'Se non hai richiesto questa email, puoi ignorarla.', 'Password Elettra aggiornata', 'La tua password è stata modificata. Accedi con la nuova password. Se non sei stato tu, contatta il tuo amministratore.'),
 'fr': ('Réinitialisez votre mot de passe Elettra', 'Choisissez un nouveau mot de passe', 'Ce lien expire à', 'Si vous n’avez pas demandé cet email, vous pouvez l’ignorer.', 'Mot de passe Elettra modifié', 'Votre mot de passe a été modifié. Connectez-vous avec le nouveau mot de passe. Si ce n’était pas vous, contactez votre administrateur.'),
 'de': ('Elettra-Passwort zurücksetzen', 'Neues Passwort wählen', 'Dieser Link läuft ab um', 'Wenn Sie diese E-Mail nicht angefordert haben, können Sie sie ignorieren.', 'Elettra-Passwort aktualisiert', 'Ihr Passwort wurde geändert. Melden Sie sich mit dem neuen Passwort an. Wenn Sie dies nicht waren, kontaktieren Sie Ihre Administration.'),
}


def render_mail(row, payload, settings):
    words = TEXT[payload['language']]
    message = EmailMessage()
    message['From'] = settings.mail.sender
    message['To'] = payload['email']
    message['Message-ID'] = f'<elettra-recovery-{row["id"]}@supsi.ch>'
    message['Date'] = format_datetime(row.get('created_at',row['expires_at']-timedelta(minutes=15)))
    if row['purpose'] == 'reset_link':
        from urllib.parse import quote
        link = settings.public_base_url + '#reset-password?token=' + quote(payload['token'], safe='')
        expiry = row['expires_at'].isoformat()
        message['Subject'] = words[0]
        message.set_content(f'{words[1]}:\n{link}\n\n{words[2]} {expiry}\n\n{words[3]}',cte='quoted-printable')
        message.add_alternative(f'<p>{escape(words[1])}: <a href="{escape(link,quote=True)}">{escape(words[1])}</a></p><p>{escape(words[2])} {escape(expiry)}</p><p>{escape(words[3])}</p>', subtype='html',cte='quoted-printable')
    else:
        message['Subject'] = words[4]
        message.set_content(words[5],cte='quoted-printable')
        message.add_alternative(f'<p>{escape(words[5])}</p>', subtype='html',cte='quoted-printable')
    return message.as_string(policy=SMTP if payload['email'].isascii() else SMTPUTF8)


async def send_mail(row, payload, settings):
    return await send_rendered_mail(render_mail(row, payload, settings), payload["email"], settings)


async def send_rendered_mail(message, recipient, settings):
    """Same private bounded transport for recovery and verification messages."""
    mail = settings.mail
    request = {'host':mail.host,'port':mail.port,'tls':mail.tls,'sender':mail.sender,
               'username':mail.username,'password':mail.password.get_secret_value() if mail.password else None,
               'oauth_token':mail.oauth_token.get_secret_value() if mail.oauth_token else None,
               'recipient':recipient,'message':message}
    process = await asyncio.create_subprocess_exec(sys.executable, '-m', 'scripts.send_recovery_mail',
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(process.communicate(json.dumps(request).encode()), 15)
        code = out.decode().strip()
        if process.returncode != 0 or code != 'sent':
            raise RecoveryError('mail_permanent' if code == 'permanent' else 'mail_temporary')
    except (asyncio.TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
        await process.communicate()
        if asyncio.current_task().cancelling():
            raise
        raise RecoveryError('mail_temporary') from None
