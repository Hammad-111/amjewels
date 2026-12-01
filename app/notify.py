"""Optional e-mail alerts. Never blocks or breaks an order if SMTP is missing or fails."""
import logging
import smtplib
import threading
from email.message import EmailMessage

log = logging.getLogger("amjewels.notify")


def _send(cfg, subject, body):
    try:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = cfg["SMTP_USER"]
        msg["To"] = cfg["NOTIFY_EMAIL"]
        msg.set_content(body)
        if int(cfg["SMTP_PORT"]) == 465:
            with smtplib.SMTP_SSL(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=15) as s:
                s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
                s.send_message(msg)
        else:
            with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=15) as s:
                s.starttls()
                s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
                s.send_message(msg)
    except Exception:  # noqa: BLE001 - alerting must never raise
        log.exception("Could not send notification e-mail")


def notify_owner(cfg, subject, body):
    if not (cfg.get("SMTP_HOST") and cfg.get("SMTP_USER") and cfg.get("NOTIFY_EMAIL")):
        return
    threading.Thread(target=_send, args=(dict(cfg), subject, body), daemon=True).start()
