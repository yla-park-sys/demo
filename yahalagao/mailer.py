"""Sending email through Brevo's transactional API. Used for login codes (otp.py) and booking confirmations (notify.py)."""
import json, os, threading, urllib.error, urllib.request
from .service import BookingError

BREVO_URL = "https://api.brevo.com/v3/smtp/email"
ASYNC = True            # tests switch this off so they can look at the result straight away


def configured():
    return bool(os.environ.get("BREVO_API_KEY", "").strip())


def deliver(to, subject, html, text):
    """Send one email. Raises BookingError when it can't be sent. Never logs the key, the address or the message."""
    key = os.environ.get("BREVO_API_KEY", "").strip()
    if not key:
        raise BookingError("email_not_configured", "Email login is not set up yet. Please try again later.", 503)
    payload = {"sender": {"name": "Yahalagao", "email": os.environ.get("OTP_FROM_EMAIL", "no-reply@yahalagao.com")},
               "to": [{"email": to}], "replyTo": {"email": os.environ.get("OTP_REPLY_TO", "support@yahalagao.com")},
               "subject": subject, "htmlContent": html, "textContent": text}
    req = urllib.request.Request(BREVO_URL, data=json.dumps(payload).encode(), method="POST",
                                 headers={"api-key": key, "accept": "application/json", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read()
    except urllib.error.HTTPError as e:
        print("brevo error", e.code, e.read()[:300])
        raise BookingError("email_failed", "We couldn't send the email right now. Please try again in a minute.", 502)
    except Exception as e:
        print("brevo error", type(e).__name__)
        raise BookingError("email_failed", "We couldn't send the email right now. Please try again in a minute.", 502)


def in_background(fn, *args):
    """Run fn(*args) without making the visitor wait. Any failure is only logged: it must never undo a booking."""
    def run():
        try:
            fn(*args)
        except Exception as e:
            print("background email failed:", type(e).__name__, getattr(e, "code", ""))
    if ASYNC:
        threading.Thread(target=run, daemon=True).start()
    else:
        run()
