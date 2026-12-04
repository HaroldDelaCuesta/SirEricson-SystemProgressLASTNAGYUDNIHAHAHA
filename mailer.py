"""Sends email. With no SMTP settings it saves each message into the 'outbox' folder (and prints it),
so password-reset works on a laptop with no mail server."""
import os
import re
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage

from common import BASE_DIR

OUTBOX = os.path.join(BASE_DIR, "outbox")


def send_mail(to, subject, body):
    """Returns 'sent' or 'saved'."""
    host = os.environ.get("SMTP_HOST")
    if host:
        msg = EmailMessage()
        msg["Subject"], msg["To"] = subject, to
        msg["From"] = os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER") or "no-reply@localhost"
        msg.set_content(body)
        port = int(os.environ.get("SMTP_PORT", "587"))
        if os.environ.get("SMTP_SSL") == "1":
            server = smtplib.SMTP_SSL(host, port, timeout=15, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(host, port, timeout=15)
        with server:
            if os.environ.get("SMTP_SSL") != "1" and os.environ.get("SMTP_TLS", "1") == "1":
                server.starttls(context=ssl.create_default_context())
            if os.environ.get("SMTP_USER"):
                server.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            server.send_message(msg)
        return "sent"

    os.makedirs(OUTBOX, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = os.path.join(OUTBOX, f"{stamp}-{re.sub(r'[^a-z0-9]+', '-', to.lower())}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"To: {to}\nSubject: {subject}\n\n{body}\n")
    print(f"\n[email not sent: no SMTP set up] Saved to {path}\n{body}\n")
    return "saved"


def send_mail_safe(to, subject, body, user_id=None, path=""):
    """Like send_mail, but never breaks the page: a failure is written to the System Administrator's error log."""
    if not to:
        return "skipped"
    try:
        return send_mail(to, subject, body)
    except Exception as exc:   # noqa: BLE001  (mail servers fail in many ways)
        try:
            from common import execute
            execute("INSERT INTO system_errors (user_id, path, message) VALUES (%s,%s,%s)",
                    (user_id, (path or "/mail")[:255], f"Email failed: {type(exc).__name__}: {exc}"))
        except Exception:
            pass
        return "failed"


def account_email(kind, user, site, link, note=""):
    """Subject and body for sign-up emails. kind: received | approved | rejected."""
    name = user.get("full_name") or "resident"
    if kind == "received":
        return (f"{site}: we received your sign-up",
                f"Hello {name},\n\nThanks for signing up. Two quick steps before full access:\n"
                f"  1. The subdivision office checks your Phase, Block and Lot against the residents' list.\n"
                f"  2. The System Administrator activates your account.\n"
                f"You'll get another email when your account is active.\n\n"
                f"You can log in at any time to see the status of your application:\n{link}\n")
    if kind == "approved":
        return (f"{site}: your account is approved",
                f"Hello {name},\n\nYour resident account was approved. You can now report problems, follow "
                f"announcements and use Lost & Found:\n{link}\n")
    return (f"{site}: your sign-up needs changes",
            f"Hello {name},\n\nThe subdivision office couldn't approve your sign-up yet.\n\nReason: {note}\n\n"
            f"Log in to correct your details and send it again:\n{link}\n")
