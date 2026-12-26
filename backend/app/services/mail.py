"""Email through a person's own mail account (SMTP): temporary passwords and news about accounts. Nothing else is mailed."""
from __future__ import annotations

import asyncio
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from ..config import redact, register_secret
from ..settings_store import SettingsStore

KEYS = ("mail_host", "mail_port", "mail_security", "mail_username", "mail_password", "mail_from")
_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


class MailError(Exception):
    """Said plainly, for the page."""


def clean(address: str) -> str:
    """The address, or ValueError."""
    address = address.strip()
    if len(address) > 254 or not _ADDRESS.fullmatch(address):
        raise ValueError("This isn't an email address.")
    return address


def sender(s: dict) -> str:
    return s["mail_from"] or s["mail_username"]


def ready(store: SettingsStore) -> bool:
    return bool(store["mail_host"] and _ADDRESS.fullmatch(sender({k: store[k] for k in KEYS})))


def _deliver(s: dict, to: str, subject: str, text: str) -> None:
    m = EmailMessage()
    m["Subject"], m["To"], m["Date"] = subject, to, formatdate(localtime=True)
    m["From"] = formataddr(("TransArr", sender(s)))
    m["Message-ID"] = make_msgid(domain=sender(s).rsplit("@", 1)[1])
    m.set_content(text)
    secure = ssl.create_default_context()
    if s["mail_security"] == "tls":
        server = smtplib.SMTP_SSL(s["mail_host"], s["mail_port"], timeout=20, context=secure)
    else:
        server = smtplib.SMTP(s["mail_host"], s["mail_port"], timeout=20)
    with server:
        if s["mail_security"] == "starttls":
            server.starttls(context=secure)
        if s["mail_username"] and s["mail_password"]:
            password = s["mail_password"]
            if "gmail" in s["mail_host"].lower():  # Google shows its app passwords with spaces
                password = password.replace(" ", "")
            server.login(s["mail_username"], password)
        server.send_message(m)


async def send(store: SettingsStore, to: str, subject: str, text: str, typed: dict | None = None) -> None:
    s = {**{k: store[k] for k in KEYS}, **(typed or {})}
    register_secret(s["mail_password"])
    if not s["mail_host"] or not _ADDRESS.fullmatch(sender(s)):
        raise MailError("Fill in the mail server and the address TransArr sends from.")
    where = f"{s['mail_host']}, port {s['mail_port']}"
    try:
        await asyncio.to_thread(_deliver, s, to, subject, text)
    except smtplib.SMTPAuthenticationError as e:
        raise MailError("The mail server refused the username or password. Gmail and many others want an app password here, not your normal one.") from e
    except smtplib.SMTPRecipientsRefused as e:
        raise MailError(f"The mail server doesn't accept {to}.") from e
    except smtplib.SMTPSenderRefused as e:
        raise MailError(f"The mail server doesn't let you send from {sender(s)}.") from e
    except smtplib.SMTPNotSupportedError as e:
        raise MailError("The mail server can't do this. Try another choice under Security.") from e
    except (smtplib.SMTPException, UnicodeError) as e:
        raise MailError(f"The mail server refused: {redact(str(e))[:300]}") from e
    except ssl.SSLCertVerificationError as e:
        raise MailError(f"The certificate of {s['mail_host']} can't be trusted, so nothing was sent.") from e
    except ssl.SSLError as e:
        raise MailError(f"No secure connection to {where}. Try another choice under Security, or another port.") from e
    except OSError as e:
        raise MailError(f"There's no answer from {where}. Check the address and the port.") from e
