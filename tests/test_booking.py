import threading, time
import pytest
from yahalagao import db, service
from yahalagao.adapters.base import FeedDown


@pytest.fixture
def path(tmp_path):
    p = str(tmp_path / "t.db")
    db.init_db(p)
    c = db.connect(p)
    for i in range(1, 15):
        c.execute("INSERT INTO users(phone,created_at) VALUES(?,?)", (f"90000000{i:02d}", time.time()))
    c.close()
    return p


def first_slot(path, kind="car"):
    c = db.connect(path)
    sid = c.execute("SELECT id FROM slots WHERE kind=? ORDER BY id LIMIT 1", (kind,)).fetchone()[0]
    c.close()
    return sid


def test_two_users_cannot_double_book_same_slot_at_same_time(path):
    """12 users race for one slot in overlapping windows: exactly one wins."""
    slot, start = first_slot(path), time.time() + 3600
    results, barrier = [], threading.Barrier(12)

    def attempt(uid):
        c = db.connect(path)
        barrier.wait()
        try:
            service.create_hold(c, uid, slot, "car", start, 2)
            results.append("ok")
        except service.BookingError as e:
            results.append(e.code)
        finally:
            c.close()

    threads = [threading.Thread(target=attempt, args=(u,)) for u in range(1, 13)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 1
    assert results.count("slot_taken") == 11
    c = db.connect(path)
    assert c.execute("SELECT COUNT(*) FROM bookings WHERE slot_id=?", (slot,)).fetchone()[0] == 1


def test_overlap_rules(path):
    c, slot, t = db.connect(path), first_slot(path), time.time() + 3600
    service.create_hold(c, 1, slot, "car", t, 1)                       # t .. t+1h
    with pytest.raises(service.BookingError):                          # overlaps
        service.create_hold(c, 2, slot, "car", t + 1800, 1)
    service.create_hold(c, 3, slot, "car", t + 3600, 1)                # back-to-back is fine


def test_unpaid_hold_expires_and_frees_slot(path):
    c, slot, t = db.connect(path), first_slot(path), time.time() + 3600
    now = time.time()
    bid = service.create_hold(c, 1, slot, "car", t, 1, now=now)
    with pytest.raises(service.BookingError):                          # still held at +9 min
        service.create_hold(c, 2, slot, "car", t, 1, now=now + 540)
    later = now + service.HOLD_SECONDS + 1                              # 10 min passed, no payment
    service.create_hold(c, 2, slot, "car", t, 1, now=later)            # slot is free again (even before the sweeper runs)
    assert service.expire_holds(c, now=later) >= 1
    assert c.execute("SELECT status FROM bookings WHERE id=?", (bid,)).fetchone()[0] == "expired"


def test_cannot_pay_after_hold_expired_but_can_before(path):
    c, slot, t, now = db.connect(path), first_slot(path), time.time() + 3600, time.time()
    late = service.create_hold(c, 1, slot, "car", t, 1, now=now)
    with pytest.raises(service.BookingError) as e:
        service.pay(c, late, 1, "KA01AB1234", now=now + 601)
    assert e.value.code == "hold_expired"
    ok = service.create_hold(c, 2, slot, "car", t, 1, now=now + 602)
    service.pay(c, ok, 2, "KA01AB1234", now=now + 603)
    assert c.execute("SELECT status FROM bookings WHERE id=?", (ok,)).fetchone()[0] == "paid"
    with pytest.raises(service.BookingError):                          # paid slot stays blocked after any hold time
        service.create_hold(c, 3, slot, "car", t, 1, now=now + 5000)


def test_vehicle_type_must_match_bay(path):
    c = db.connect(path)
    with pytest.raises(service.BookingError) as e:
        service.create_hold(c, 1, first_slot(path, "bike"), "car", time.time() + 600, 1)
    assert e.value.code == "wrong_slot_type"


class Stub:
    def __init__(self, ok=True): self.ok = ok
    snap = {"total": 100, "free": 40, "zones": [], "updated_at": 0}
    def get_availability(self):
        if not self.ok: raise FeedDown("down")
        return dict(self.snap, updated_at=time.time())
    def last_known(self): return dict(self.snap, updated_at=time.time() - 120)


def test_availability_is_reported_free_minus_reservations_and_survives_feed_outage(path):
    c, slot, t, now = db.connect(path), first_slot(path), time.time() + 3600, time.time()
    mall = c.execute("SELECT * FROM malls LIMIT 1").fetchone()
    assert service.mall_availability(c, mall, Stub(), t, t + 3600, now)["free"] == 40
    service.create_hold(c, 1, slot, "car", t, 1)
    a = service.mall_availability(c, mall, Stub(), t, t + 3600, now)
    assert a["free"] == 39 and a["reserved"] == 1 and a["feed_ok"]
    down = service.mall_availability(c, mall, Stub(ok=False), t, t + 3600, now)
    assert not down["feed_ok"] and "unavailable" in down["message"] and down["free"] == 39


def two_car_slots(path):
    c = db.connect(path)
    ids = [r[0] for r in c.execute("SELECT id FROM slots WHERE kind='car' ORDER BY id LIMIT 2")]
    c.close()
    return ids


def test_same_vehicle_cannot_hold_two_slots_at_overlapping_times(path):
    """Reproduces the reported bug: one car booked into G-22 and B1-02 for the same time."""
    c, (s1, s2), t, now = db.connect(path), two_car_slots(path), time.time() + 3600, time.time()
    a = service.create_hold(c, 1, s1, "car", t, 4, now=now)
    service.pay(c, a, 1, "JH10AB1234", now=now)
    b = service.create_hold(c, 1, s2, "car", t, 4, now=now)           # holding is allowed (plate not known yet)...
    with pytest.raises(service.BookingError) as e:                     # ...but paying for the same car is refused
        service.pay(c, b, 1, "jh 10 ab 1234", now=now)                 # spacing / case don't matter
    assert e.value.code == "vehicle_busy"
    assert c.execute("SELECT status FROM bookings WHERE id=?", (b,)).fetchone()[0] == "released"  # refused booking leaves no pending hold
    again = service.create_hold(c, 2, s2, "car", t, 4, now=now)        # and the slot is free for someone else straight away
    service.pay(c, again, 2, "JH10AB9999", now=now)                    # a different car is fine
    # same car, non-overlapping time is fine
    d = service.create_hold(c, 1, s2, "car", t + 5 * 3600, 2, now=now)
    service.pay(c, d, 1, "JH10AB1234", now=now)


def otp_login(cl, email):
    assert cl.post("/api/auth/request-otp", json={"email": email}).status_code == 200
    return cl.post("/api/auth/verify", json={"email": email, "otp": "123456"}).get_json()


def test_api_rejects_same_slot_overlap_and_same_vehicle_overlap(path):
    from yahalagao.server import create_app
    from datetime import datetime, timezone
    app = create_app(path, simulate=False)
    cl = app.test_client()
    def login(phone):
        h = {"Authorization": "Bearer " + otp_login(cl, f"u{phone}@example.com")["token"]}
        assert cl.put("/api/me", json={"name": "Test User"}, headers=h).status_code == 200   # bookings need a name
        return h
    h1, h2 = login("9000000001"), login("9000000002")
    start = datetime.fromtimestamp(time.time() + 7200, timezone.utc).isoformat()
    def zones():
        return cl.get("/api/malls/phoenix-marketcity/zones", query_string={"start": start, "hours": 2, "vehicle": "car"}).get_json()["zones"]
    free = [s["id"] for z in zones() for s in z["slots"] if s["state"] == "free"]
    s1, s2 = free[0], free[1]
    body = lambda sid: {"slot_id": sid, "vehicle": "car", "start": start, "hours": 2}
    r1 = cl.post("/api/holds", json=body(s1), headers=h1); assert r1.status_code == 201
    assert cl.post("/api/holds", json=body(s1), headers=h2).status_code == 409      # same slot, different user
    assert cl.post("/api/holds", json=body(s1), headers=h1).status_code == 409      # same slot, same user again
    assert cl.post(f"/api/bookings/{r1.get_json()['id']}/pay", json={"vehicle_no": "KA01AB0001"}, headers=h1).status_code == 200
    assert len(cl.get("/api/me/bookings", headers=h1).get_json()["bookings"]) == 1   # paid booking is listed
    r2 = cl.post("/api/holds", json=body(s2), headers=h2); assert r2.status_code == 201
    assert cl.get("/api/me/bookings", headers=h2).get_json()["bookings"] == []       # an unpaid hold is NOT a booking
    bad = cl.post(f"/api/bookings/{r2.get_json()['id']}/pay", json={"vehicle_no": "KA 01 AB 0001"}, headers=h2)
    assert bad.status_code == 409 and bad.get_json()["error"] == "vehicle_busy"
    assert cl.get("/api/me/bookings", headers=h2).get_json()["bookings"] == []       # refused payment leaves nothing pending


def test_demo_tools_can_be_switched_off(path, monkeypatch):
    from yahalagao.server import create_app
    monkeypatch.setenv("DEMO_MODE", "0")
    cl = create_app(path, simulate=False).test_client()
    assert cl.get("/api/config").get_json()["demo_tools"] is False
    assert cl.post("/api/demo/feed/lulu-mall/toggle").status_code == 404
    monkeypatch.setenv("DEMO_MODE", "1")
    cl = create_app(path, simulate=False).test_client()
    assert cl.post("/api/demo/feed/lulu-mall/toggle").status_code == 200
    cl.post("/api/demo/feed/lulu-mall/toggle")
