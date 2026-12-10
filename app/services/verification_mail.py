"""Four-language verification messages over the shared private SMTP transport."""
from email.message import EmailMessage
from email.policy import SMTP, SMTPUTF8
from email.utils import format_datetime
from html import escape
from urllib.parse import quote

from app.services.recovery_mail import send_rendered_mail
from app.services.verification_crypto import VerificationError, payload_values

TEXT = {
    'en': {
        'registration': ('Confirm your Elettra registration', 'Complete your registration', 'Review your name and transport company, then choose your password. Opening this link alone does not create an account.'),
        'email_change': ('Confirm your new Elettra email address', 'Confirm your new address', 'Confirm this address explicitly. Your current address remains in use until confirmation.'),
        'invitation': ('Your Elettra account invitation', 'Accept the invitation', 'Review the invitation and choose your password to complete your account.'),
        'expiry': 'This link expires at', 'ignore': 'If you did not request this email, you can ignore it.',
        'notice': ('Elettra email address changed', 'Your Elettra account email address has been changed. If this was not you, contact your administrator.'),
    },
    'it': {
        'registration': ('Conferma la registrazione a Elettra', 'Completa la registrazione', 'Controlla nome e azienda di trasporto, poi scegli la password. La sola apertura del link non crea un account.'),
        'email_change': ('Conferma il nuovo indirizzo e-mail Elettra', 'Conferma il nuovo indirizzo', 'Conferma esplicitamente questo indirizzo. Fino alla conferma resta in uso quello attuale.'),
        'invitation': ('Invito per il tuo account Elettra', 'Accetta l’invito', 'Controlla l’invito e scegli la password per completare il tuo account.'),
        'expiry': 'Questo link scade alle', 'ignore': 'Se non hai richiesto questa e-mail, puoi ignorarla.',
        'notice': ('Indirizzo e-mail Elettra modificato', 'L’indirizzo e-mail del tuo account Elettra è stato modificato. Se non sei stato tu, contatta il tuo amministratore.'),
    },
    'fr': {
        'registration': ('Confirmez votre inscription à Elettra', 'Terminer l’inscription', 'Vérifiez votre nom et votre entreprise de transport, puis choisissez votre mot de passe. Ouvrir ce lien seul ne crée pas de compte.'),
        'email_change': ('Confirmez votre nouvelle adresse e-mail Elettra', 'Confirmer la nouvelle adresse', 'Confirmez explicitement cette adresse. L’adresse actuelle reste utilisée jusqu’à la confirmation.'),
        'invitation': ('Invitation pour votre compte Elettra', 'Accepter l’invitation', 'Vérifiez l’invitation et choisissez votre mot de passe pour terminer votre compte.'),
        'expiry': 'Ce lien expire à', 'ignore': 'Si vous n’avez pas demandé cet e-mail, vous pouvez l’ignorer.',
        'notice': ('Adresse e-mail Elettra modifiée', 'L’adresse e-mail de votre compte Elettra a été modifiée. Si ce n’était pas vous, contactez votre administrateur.'),
    },
    'de': {
        'registration': ('Elettra-Registrierung bestätigen', 'Registrierung abschliessen', 'Prüfen Sie Name und Transportunternehmen und wählen Sie Ihr Passwort. Das Öffnen dieses Links allein erstellt kein Konto.'),
        'email_change': ('Neue Elettra-E-Mail-Adresse bestätigen', 'Neue Adresse bestätigen', 'Bestätigen Sie diese Adresse ausdrücklich. Bis dahin bleibt die bisherige Adresse in Gebrauch.'),
        'invitation': ('Einladung für Ihr Elettra-Konto', 'Einladung annehmen', 'Prüfen Sie die Einladung und wählen Sie Ihr Passwort, um Ihr Konto abzuschliessen.'),
        'expiry': 'Dieser Link läuft ab um', 'ignore': 'Wenn Sie diese E-Mail nicht angefordert haben, können Sie sie ignorieren.',
        'notice': ('Elettra-E-Mail-Adresse geändert', 'Die E-Mail-Adresse Ihres Elettra-Kontos wurde geändert. Wenn Sie dies nicht waren, kontaktieren Sie Ihre Administration.'),
    },
}
ROUTES = {'registration': 'verify-email', 'email_change': 'confirm-email-change', 'invitation': 'accept-invitation'}


def render_mail(row, payload, settings):
    payload = payload_values(payload)
    if row['purpose'] not in ROUTES:
        raise VerificationError()
    words = TEXT[payload['language']]
    message = EmailMessage()
    message['From'] = settings.mail.sender
    message['To'] = payload['email']
    message['Date'] = format_datetime(row['created_at'])
    domain = settings.mail.sender.rsplit('@', 1)[1]
    message['Message-ID'] = f'<elettra-verification-{row["id"]}@{domain}>'
    if row['delivery_kind'] == 'email_changed_notice':
        if row['purpose'] != 'email_change' or 'token' in payload:
            raise VerificationError()
        subject, text = words['notice']
        message['Subject'] = subject
        message.set_content(text, cte='quoted-printable')
        message.add_alternative(f'<p>{escape(text)}</p>', subtype='html', cte='quoted-printable')
    elif row['delivery_kind'] == 'verification_link':
        if 'token' not in payload:
            raise VerificationError()
        subject, action, explanation = words[row['purpose']]
        link = settings.public_base_url + '#' + ROUTES[row['purpose']] + '?token=' + quote(payload['token'], safe='')
        expiry = row['expires_at'].isoformat()
        message['Subject'] = subject
        message.set_content(f'{action}:\n{link}\n\n{explanation}\n\n{words["expiry"]} {expiry}\n\n{words["ignore"]}', cte='quoted-printable')
        message.add_alternative(f'<p><a href="{escape(link, quote=True)}">{escape(action)}</a></p><p>{escape(explanation)}</p><p>{escape(words["expiry"])} {escape(expiry)}</p><p>{escape(words["ignore"])}</p>', subtype='html', cte='quoted-printable')
    else:
        raise VerificationError()
    return message.as_string(policy=SMTP if payload['email'].isascii() else SMTPUTF8)


async def send_mail(row, payload, settings):
    return await send_rendered_mail(render_mail(row, payload, settings), payload['email'], settings)
