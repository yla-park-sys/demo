"""Email one-time codes (OTP) for sign-in.

* A 6-digit code is emailed through Brevo and is valid for 5 minutes.
* Only a keyed hash of the code is stored (HMAC-SHA256), never the code itself.
* A code can be tried 5 times, then it is thrown away. A new code replaces the old one.
* Limits: one code per address every 30 seconds, 5 per address per hour, 20 requests per IP address per hour.

Modes (env OTP_MODE = "email" or "demo"; if unset: "email" when BREVO_API_KEY is set, otherwise "demo"):
  email : the real thing. Needs BREVO_API_KEY. Nothing about the code is ever sent back to the browser.
  demo  : no email is sent and the code is always 123456. For local work and the automated tests only.
"""
import hashlib, hmac, json, os, re, secrets, threading, time, urllib.error, urllib.request
from .service import BookingError

CODE_TTL = 300
MAX_TRIES = 5
RESEND_GAP = 30
MAX_SENDS_PER_HOUR = 5
IP_MAX_PER_HOUR = 20
DEMO_CODE = "123456"
BREVO_URL = "https://api.brevo.com/v3/smtp/email"

_ip_hits = {}
_lock = threading.Lock()


def mode():
    m = os.environ.get("OTP_MODE", "").strip().lower()
    if m in ("demo", "email"):
        return m
    return "email" if os.environ.get("BREVO_API_KEY", "").strip() else "demo"


def clean_email(raw):
    e = str(raw or "").strip().lower()
    if len(e) > 120 or not re.fullmatch(r"[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+", e):
        raise BookingError("bad_email", "Enter a valid email address.", 400)
    return e


def _secret(conn):
    env = os.environ.get("OTP_SECRET", "").strip()
    if env:
        return env.encode()
    row = conn.execute("SELECT value FROM meta WHERE key='otp_secret'").fetchone()
    if not row:
        conn.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('otp_secret',?)", (secrets.token_hex(32),))
        row = conn.execute("SELECT value FROM meta WHERE key='otp_secret'").fetchone()
    return row["value"].encode()


def _hash(conn, email, code):
    return hmac.new(_secret(conn), f"{email}:{code}".encode(), hashlib.sha256).hexdigest()


def _ip_ok(ip, now):
    with _lock:
        hits = [t for t in _ip_hits.get(ip, []) if now - t < 3600]
        if len(hits) >= IP_MAX_PER_HOUR:
            _ip_hits[ip] = hits
            return False
        hits.append(now)
        _ip_hits[ip] = hits
        if len(_ip_hits) > 5000:          # keep memory small: forget addresses that have gone quiet
            for k in [k for k, v in _ip_hits.items() if not v or now - v[-1] > 3600]:
                _ip_hits.pop(k, None)
        return True


def email_body(code):
    text = (f"Your Yahalagao login code is {code}.\n\nIt is valid for 5 minutes. If you did not ask for it, you can ignore this email.\n"
            "Never share this code with anyone.\n\nYahalagao - live mall parking")
    html = f"""<!doctype html><html><body style="margin:0;background:#f3f6f6;font-family:Arial,Helvetica,sans-serif;color:#1f2933">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6f6;padding:24px 12px"><tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:440px;background:#ffffff;border-radius:14px;overflow:hidden">
<tr><td style="background:#0f766e;padding:18px 24px;color:#ffffff;font-size:20px;font-weight:700">Yahalagao</td></tr>
<tr><td style="padding:26px 24px 8px;font-size:16px">Your login code is</td></tr>
<tr><td align="center" style="padding:6px 24px 14px"><div style="display:inline-block;background:#e6f4f2;color:#0f766e;font-size:34px;font-weight:700;letter-spacing:8px;padding:14px 22px;border-radius:10px">{code}</div></td></tr>
<tr><td style="padding:0 24px 22px;font-size:14px;line-height:1.5;color:#52606d">It is valid for <b>5 minutes</b>. Never share this code with anyone. If you did not ask for it, you can ignore this email.</td></tr>
<tr><td style="padding:14px 24px;background:#f8fafa;font-size:12px;color:#7b8794">Yahalagao - live mall parking</td></tr>
</table></td></tr></table></body></html>"""
    return text, html


def send_email(to, code):
    """Send the code through Brevo's transactional email API. Raises BookingError if it can't be sent."""
    key = os.environ.get("BREVO_API_KEY", "").strip()
    if not key:
        raise BookingError("email_not_configured", "Email login is not set up yet. Please try again later.", 503)
    text, html = email_body(code)
    payload = {"sender": {"name": "Yahalagao", "email": os.environ.get("OTP_FROM_EMAIL", "no-reply@yahalagao.com")},
               "to": [{"email": to}], "replyTo": {"email": os.environ.get("OTP_REPLY_TO", "support@yahalagao.com")},
               "subject": f"{code} is your Yahalagao login code", "htmlContent": html, "textContent": text}
    req = urllib.request.Request(BREVO_URL, data=json.dumps(payload).encode(), method="POST",
                                 headers={"api-key": key, "accept": "application/json", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read()
    except urllib.error.HTTPError as e:      # never log the key or the code
        print("brevo error", e.code, e.read()[:300])
        raise BookingError("email_failed", "We couldn't send the email right now. Please try again in a minute.", 502)
    except Exception as e:
        print("brevo error", type(e).__name__)
        raise BookingError("email_failed", "We couldn't send the email right now. Please try again in a minute.", 502)


def request_code(conn, raw_email, ip="", now=None):
    now = time.time() if now is None else now
    email = clean_email(raw_email)
    if not _ip_ok(ip or "?", now):
        raise BookingError("rate_limited", "Too many requests. Please try again in a while.", 429)
    row = conn.execute("SELECT * FROM otps WHERE email=?", (email,)).fetchone()
    if row and now - row["last_sent"] < RESEND_GAP:
        wait = int(RESEND_GAP - (now - row["last_sent"])) + 1
        raise BookingError("too_soon", f"Please wait {wait} seconds before asking for another code.", 429)
    sends, start = (row["sends"], row["window_start"]) if row else (0, now)
    if now - start >= 3600:
        sends, start = 0, now
    if sends >= MAX_SENDS_PER_HOUR:
        raise BookingError("rate_limited", "Too many codes requested for this email. Please try again in an hour.", 429)
    demo = mode() == "demo"
    code = DEMO_CODE if demo else f"{secrets.randbelow(10 ** 6):06d}"
    if not demo:
        send_email(email, code)           # no database lock is held while we wait for Brevo; if it fails nothing is stored
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("""INSERT INTO otps(email,code_hash,expires_at,tries,last_sent,window_start,sends) VALUES(?,?,?,?,?,?,?)
                        ON CONFLICT(email) DO UPDATE SET code_hash=excluded.code_hash, expires_at=excluded.expires_at, tries=0,
                        last_sent=excluded.last_sent, window_start=excluded.window_start, sends=excluded.sends""",
                     (email, _hash(conn, email, code), now + CODE_TTL, 0, now, start, sends + 1))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return {"sent": True, "demo_otp": code if demo else None, "expires_in": CODE_TTL}


def verify_code(conn, raw_email, raw_code, now=None):
    """Return the (clean) email if the code is right. Every wrong try is counted, so a code can't be guessed."""
    now = time.time() if now is None else now
    email = clean_email(raw_email)
    code = re.sub(r"\D", "", str(raw_code or ""))
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM otps WHERE email=?", (email,)).fetchone()
        if not row or row["expires_at"] < now:
            if row:
                conn.execute("DELETE FROM otps WHERE email=?", (email,))
            conn.execute("COMMIT")
            raise BookingError("otp_expired", "That code has expired. Ask for a new one.", 401)
        if hmac.compare_digest(row["code_hash"], _hash(conn, email, code)) and len(code) == 6:
            conn.execute("DELETE FROM otps WHERE email=?", (email,))
            conn.execute("COMMIT")
            return email
        tries = row["tries"] + 1
        if tries >= MAX_TRIES:
            conn.execute("DELETE FROM otps WHERE email=?", (email,))
            conn.execute("COMMIT")
            raise BookingError("otp_locked", "Too many wrong tries. Ask for a new code.", 401)
        conn.execute("UPDATE otps SET tries=? WHERE email=?", (tries, email))
        conn.execute("COMMIT")
        left = MAX_TRIES - tries
        raise BookingError("bad_otp", f"That code is not right. {left} {'try' if left == 1 else 'tries'} left.", 401)
    except BookingError:
        raise
    except BaseException:
        conn.execute("ROLLBACK")
        raise
