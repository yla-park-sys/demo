import json, time
import pytest
from yahalagao import db, mailer, otp
from yahalagao.server import create_app


@pytest.fixture
def real(monkeypatch, tmp_path):
    """Email mode with a fake Brevo: the 'sent' emails are collected in a list."""
    monkeypatch.setenv("OTP_MODE", "email")
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setattr(otp, "RESEND_GAP", 30)
    monkeypatch.setattr(otp, "MAX_SENDS_PER_HOUR", 5)
    monkeypatch.setattr(otp, "IP_MAX_PER_HOUR", 20)
    sent = []
    monkeypatch.setattr(otp, "send_email", lambda to, code: sent.append((to, code)))
    app = create_app(str(tmp_path / "t.db"), simulate=False)
    return app.test_client(), sent, str(tmp_path / "t.db")


def req(c, email="asha@example.com"):
    return c.post("/api/auth/request-otp", json={"email": email})


def ver(c, code, email="asha@example.com"):
    return c.post("/api/auth/verify", json={"email": email, "otp": code})


def test_real_code_is_emailed_never_returned_and_logs_in(real):
    c, sent, _ = real
    r = req(c)
    assert r.status_code == 200 and "demo_otp" not in r.get_json()
    (to, code), = sent
    assert to == "asha@example.com" and len(code) == 6 and code.isdigit()
    assert ver(c, "000000" if code != "000000" else "111111").status_code == 401
    ok = ver(c, code).get_json()
    assert ok["token"] and ok["email"] == "asha@example.com" and ok["profile_complete"] is False
    assert ver(c, code).status_code == 401                      # a code works once


def test_email_is_case_insensitive_and_same_account(real, monkeypatch):
    c, sent, _ = real
    req(c, "Asha@Example.com"); t1 = ver(c, sent[-1][1], "ASHA@example.com").get_json()
    me = c.get("/api/me", headers={"Authorization": "Bearer " + t1["token"]}).get_json()
    assert me["email"] == "asha@example.com"
    monkeypatch.setattr(otp, "RESEND_GAP", 0)
    req(c, "asha@example.com"); t2 = ver(c, sent[-1][1], "asha@example.com").get_json()
    c2 = c.get("/api/me", headers={"Authorization": "Bearer " + t2["token"]}).get_json()
    assert c2["email"] == me["email"]


def test_only_a_hash_is_stored(real):
    c, sent, path = real
    req(c)
    row = db.connect(path).execute("SELECT * FROM otps").fetchone()
    assert sent[0][1] not in row["code_hash"] and len(row["code_hash"]) == 64
    assert sent[0][1] not in json.dumps(dict(row))


def test_code_expires_after_five_minutes(real):
    c, sent, path = real
    req(c)
    cx = db.connect(path)
    cx.execute("UPDATE otps SET expires_at=?", (time.time() - 1,))
    r = ver(c, sent[0][1])
    assert r.status_code == 401 and r.get_json()["error"] == "otp_expired"


def test_five_wrong_tries_lock_the_code_even_for_the_right_one(real):
    c, sent, _ = real
    req(c)
    right = sent[0][1]; wrong = "123456" if right != "123456" else "654321"
    for i in range(4):
        r = ver(c, wrong); assert r.get_json()["error"] == "bad_otp"
    assert "1 try left" in r.get_json()["message"]
    assert ver(c, wrong).get_json()["error"] == "otp_locked"         # the 5th wrong try throws the code away
    assert ver(c, right).status_code == 401


def test_resend_gap_hourly_cap_and_new_code_replaces_old(real):
    c, sent, path = real
    assert req(c).status_code == 200
    r = req(c); assert r.status_code == 429 and r.get_json()["error"] == "too_soon"
    cx = db.connect(path)
    for n in range(4):
        cx.execute("UPDATE otps SET last_sent=last_sent-31")
        assert req(c).status_code == 200
    cx.execute("UPDATE otps SET last_sent=last_sent-31")
    r = req(c); assert r.status_code == 429 and r.get_json()["error"] == "rate_limited"
    old, new = sent[0][1], sent[-1][1]
    assert len(sent) == 5
    if old != new:
        assert ver(c, old).status_code == 401


def test_ip_limit(real):
    c, sent, _ = real
    for i in range(20):
        assert req(c, f"user{i}@example.com").status_code == 200
    assert req(c, "another@example.com").status_code == 429


def test_bad_email_and_missing_key_and_brevo_failure(real, monkeypatch):
    c, sent, path = real
    assert req(c, "not-an-email").status_code == 400 and req(c, "").status_code == 400
    monkeypatch.undo()                                   # the real send_email again, no key set
    monkeypatch.setenv("OTP_MODE", "email"); monkeypatch.delenv("BREVO_API_KEY", raising=False)
    r = req(c, "x@example.com")
    assert r.status_code == 503 and r.get_json()["error"] == "email_not_configured"
    assert db.connect(path).execute("SELECT COUNT(*) FROM otps").fetchone()[0] == 0   # nothing stored when the email didn't go out


def test_brevo_request_is_built_correctly(monkeypatch):
    seen = {}
    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b"{}"
    def fake(req, timeout):
        seen.update(url=req.full_url, headers={k.lower(): v for k, v in req.header_items()}, body=json.loads(req.data), timeout=timeout)
        return Resp()
    monkeypatch.setenv("BREVO_API_KEY", "k-123")
    monkeypatch.setattr(mailer.urllib.request, "urlopen", fake)
    otp.send_email("asha@example.com", "482913")
    b = seen["body"]
    assert seen["url"] == "https://api.brevo.com/v3/smtp/email" and seen["headers"]["api-key"] == "k-123"
    assert b["sender"]["email"] == "no-reply@yahalagao.com" and b["replyTo"]["email"] == "support@yahalagao.com"
    assert b["to"] == [{"email": "asha@example.com"}] and "482913" in b["htmlContent"] and "482913" in b["textContent"]
    assert seen["timeout"] == 10


def test_brevo_http_error_is_a_clean_502(monkeypatch):
    def boom(req, timeout):
        raise mailer.urllib.error.HTTPError(req.full_url, 401, "bad key", {}, __import__("io").BytesIO(b"{}"))
    monkeypatch.setenv("BREVO_API_KEY", "k"); monkeypatch.setattr(mailer.urllib.request, "urlopen", boom)
    with pytest.raises(Exception) as e:
        otp.send_email("a@b.co", "123456")
    assert getattr(e.value, "status", None) == 502


def test_demo_mode_is_only_when_nothing_is_set(monkeypatch):
    monkeypatch.delenv("OTP_MODE", raising=False); monkeypatch.delenv("BREVO_API_KEY", raising=False)
    assert otp.mode() == "demo"
    monkeypatch.setenv("BREVO_API_KEY", "k"); assert otp.mode() == "email"
    monkeypatch.setenv("OTP_MODE", "demo"); assert otp.mode() == "demo"


def test_old_database_with_phone_not_null_is_upgraded(tmp_path):
    import sqlite3
    p = str(tmp_path / "old.db")
    o = sqlite3.connect(p)
    o.executescript("""CREATE TABLE users(id INTEGER PRIMARY KEY, phone TEXT UNIQUE NOT NULL, token TEXT, created_at REAL, name TEXT, email TEXT);
        INSERT INTO users(phone,name,email) VALUES('9111111111','A','dup@x.com'),('9222222222','B','DUP@x.com'),('9333333333','C',NULL);""")
    o.commit(); o.close()
    db.init_db(p)
    c = db.connect(p)
    assert [r["name"] for r in c.execute("SELECT name FROM users ORDER BY id")] == ["A", "B", "C"]
    assert c.execute("SELECT email FROM users WHERE name='B'").fetchone()[0] is None      # a repeated email keeps its first owner only
    c.execute("INSERT INTO users(email) VALUES('new@x.com')")                              # no phone needed any more


# ---------- booking confirmation email ----------
def _paid_booking(c, email, vno="KA 01 AB 1234"):
    from datetime import datetime, timezone
    c.post("/api/auth/request-otp", json={"email": email})
    h = {"Authorization": "Bearer " + c.post("/api/auth/verify", json={"email": email, "otp": "123456"}).get_json()["token"]}
    assert c.put("/api/me", json={"name": "Asha Rao"}, headers=h).status_code == 200
    start = datetime.fromtimestamp(time.time() + 7200, timezone.utc).isoformat()
    z = c.get("/api/malls/phoenix-marketcity/zones", query_string={"start": start, "hours": 2, "vehicle": "car"}).get_json()["zones"]
    slot = next(s["id"] for zz in z for s in zz["slots"] if s["state"] == "free")
    b = c.post("/api/holds", json={"slot_id": slot, "vehicle": "car", "start": start, "hours": 2}, headers=h).get_json()
    return h, b["id"], lambda: c.post(f"/api/bookings/{b['id']}/pay", json={"vehicle_no": vno}, headers=h)


@pytest.fixture
def mail(monkeypatch, tmp_path):
    """Login codes stay in demo mode (123456); notify.should_send is switched on/off by each test. 'sent' collects the emails."""
    from yahalagao import notify
    monkeypatch.setattr(mailer, "ASYNC", False)
    sent = []
    monkeypatch.setattr(mailer, "deliver", lambda to, subject, html, text: sent.append((to, subject, html, text)))
    app = create_app(str(tmp_path / "m.db"), simulate=False)
    return app.test_client(), sent, lambda on: monkeypatch.setattr(notify, "should_send", lambda: on)


def test_confirmation_email_is_sent_once_with_the_booking_details(mail):
    c, sent, switch = mail
    switch(True)
    h, bid, pay = _paid_booking(c, "asha@example.com")
    assert pay().status_code == 200
    assert len(sent) == 1
    to, subject, html, text = sent[0]
    code = c.get(f"/api/bookings/{bid}", headers=h).get_json()["code"]
    assert to == "asha@example.com" and "Phoenix Marketcity" in subject
    for part in (code, "KA 01 AB 1234", "Phoenix Marketcity", "2 hours", "/#/confirm/%d" % bid, "google.com/maps/dir"):
        assert part in text, part
        assert part in html, part
    assert "Hi Asha Rao," in text and "no real payment was taken" in text      # the payment is still the fake one
    assert pay().status_code == 200 and len(sent) == 1                         # paying again does not email again


def test_no_confirmation_email_when_switched_off_or_when_payment_is_refused(mail):
    c, sent, switch = mail
    switch(False)
    h, bid, pay = _paid_booking(c, "asha@example.com")
    assert pay().status_code == 200 and sent == []                             # demo mode / no Brevo key: nothing is sent
    switch(True)
    h2, bid2, bad = _paid_booking(c, "asha@example.com", vno="NOTAPLATE")
    assert bad().status_code == 400 and sent == []                             # a refused payment sends nothing


def test_a_failing_email_never_breaks_the_booking(mail, monkeypatch):
    c, sent, switch = mail
    switch(True)
    def boom(*a):
        raise RuntimeError("brevo is down")
    monkeypatch.setattr(mailer, "deliver", boom)
    h, bid, pay = _paid_booking(c, "asha@example.com")
    r = pay()
    assert r.status_code == 200 and r.get_json()["status"] == "paid"           # the booking stands even though the email failed


def test_should_send_needs_a_key_and_email_mode(monkeypatch):
    from yahalagao import notify
    monkeypatch.delenv("BREVO_API_KEY", raising=False); monkeypatch.setenv("OTP_MODE", "email")
    assert notify.should_send() is False
    monkeypatch.setenv("BREVO_API_KEY", "k"); assert notify.should_send() is True
    monkeypatch.setenv("OTP_MODE", "demo"); assert notify.should_send() is False


def test_confirmation_email_escapes_names_and_shows_real_payment_wording():
    from yahalagao import notify
    b = dict(id=7, code="YL-ABC123", mall_name="<b>Mall</b>", mall_area="Saket", mall_lat=1.5, mall_lng=2.5, zone_name="L1", slot_label="A1",
             vehicle_no="KA 01 AB 1234", start_ts=1798200000, end_ts=1798207200, amount=1234, payment_ref="pay_RAZOR123")
    subject, html, text = notify.content(b, "<i>Asha</i>")
    assert "<b>Mall</b>" not in html and "&lt;b&gt;Mall&lt;/b&gt;" in html and "&lt;i&gt;Asha&lt;/i&gt;" in html
    assert "no real payment" not in text and "₹1,234" in text and "2 hours" in text


# ---------- cancellation: endpoint and email ----------
def test_cancel_endpoint_refunds_lists_it_and_emails_once(mail):
    c, sent, switch = mail
    switch(True)
    h, bid, pay = _paid_booking(c, "asha@example.com")
    assert pay().status_code == 200
    b = c.get(f"/api/bookings/{bid}", headers=h).get_json()
    assert b["cancel"]["kind"] == "free" and b["cancel"]["can_cancel"]
    n = len(sent)
    r = c.post(f"/api/bookings/{bid}/cancel", headers=h)
    out = r.get_json()
    assert r.status_code == 200 and out["status"] == "cancelled" and out["refund_amount"] == b["amount"] and out["just_cancelled"] and out["cancel"] is None
    assert len(sent) == n + 1
    to, subject, html, text = sent[-1]
    assert to == "asha@example.com" and subject.startswith("Booking cancelled: Phoenix Marketcity")
    assert b["code"] in text and b["code"] in html and "Hi Asha Rao," in text and "no real money" in text      # preview booking: nothing was really charged
    again = c.post(f"/api/bookings/{bid}/cancel", headers=h).get_json()
    assert again["status"] == "cancelled" and again["just_cancelled"] is False and len(sent) == n + 1          # no second email, no second refund
    mine = c.get("/api/me/bookings", headers=h).get_json()["bookings"]
    assert [x["status"] for x in mine if x["id"] == bid] == ["cancelled"]


def test_cancel_endpoint_blocks_other_users_and_unpaid(mail):
    c, sent, switch = mail
    switch(False)
    h, bid, pay = _paid_booking(c, "asha@example.com")
    assert c.post(f"/api/bookings/{bid}/cancel", headers=h).status_code == 409           # still only held, not paid
    pay()
    c.post("/api/auth/request-otp", json={"email": "other@example.com"})
    h2 = {"Authorization": "Bearer " + c.post("/api/auth/verify", json={"email": "other@example.com", "otp": "123456"}).get_json()["token"]}
    assert c.post(f"/api/bookings/{bid}/cancel", headers=h2).status_code == 404
    assert c.post(f"/api/bookings/{bid}/cancel").status_code == 401
    assert c.post(f"/api/bookings/{bid}/cancel", headers=h).status_code == 200 and sent == []   # demo mode: cancelled, no email


def test_confirmation_email_states_the_cancellation_rule(mail):
    c, sent, switch = mail
    switch(True)
    h, bid, pay = _paid_booking(c, "asha@example.com")
    pay()
    assert "Free cancellation until" in sent[0][3] and "Free cancellation until" in sent[0][2]


def test_cancellation_email_wording_for_real_payments_and_late_cancels():
    from yahalagao import notify
    b = dict(id=7, code="YL-ABC123", mall_name="Mall <x>", mall_area="Saket", zone_name="L1", slot_label="A1", start_ts=1798200000,
             end_ts=1798207200, amount=1234, payment_ref="pay_RAZOR123", refund_amount=900)
    subject, html, text = notify.cancellation_content(b, "Asha")
    assert "₹900 will be refunded" in text and "5 to 7 working days" in text and "Mall &lt;x&gt;" in html
    b["refund_amount"] = 0
    assert "too close to the start time" in notify.cancellation_content(b)[2]
