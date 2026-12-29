import time
import pytest
from yahalagao import db, payments, service


@pytest.fixture
def path(tmp_path):
    p = str(tmp_path / "c.db")
    db.init_db(p)
    c = db.connect(p)
    for i in range(1, 4):
        c.execute("INSERT INTO users(email,name,created_at) VALUES(?,?,?)", (f"u{i}@x.com", f"User {i}", time.time()))
    c.close()
    return p


def paid(path, uid, start_in, hours, plate="KA01AB1234", slot=None, now=None):
    """A paid booking that starts `start_in` seconds after `now`."""
    now = now or time.time()
    c = db.connect(path)
    slot = slot or c.execute("SELECT id FROM slots WHERE kind='car' ORDER BY id LIMIT 1").fetchone()[0]
    bid = service.create_hold(c, uid, slot, "car", now + start_in, hours, now)
    service.pay(c, bid, uid, plate, now)
    return c, bid, slot, now


def rates(c, bid):
    r = c.execute("""SELECT m.first_hour_rate f, m.extra_hour_rate e FROM bookings b JOIN slots s ON s.id=b.slot_id JOIN zones z ON z.id=s.zone_id
        JOIN parking_lots l ON l.id=z.lot_id JOIN malls m ON m.id=l.mall_id WHERE b.id=?""", (bid,)).fetchone()
    return r["f"], r["e"]


def test_free_cancellation_refunds_everything_and_frees_the_slot(path):
    c, bid, slot, now = paid(path, 1, 3 * 3600, 2)
    amount = c.execute("SELECT amount FROM bookings WHERE id=?", (bid,)).fetchone()[0]
    t = service.cancel(c, bid, 1, now + 60)
    assert t["kind"] == "free" and t["refund"] == amount and t["kept"] == 0
    b = c.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    assert b["status"] == "cancelled" and b["refund_amount"] == amount and b["refund_ref"].startswith("REFUND-") and b["cancelled_at"]
    service.create_hold(c, 2, slot, "car", now + 3 * 3600, 2, now + 61)           # the same slot can be booked by someone else straight away


def test_late_cancellation_keeps_the_first_hour_with_fee_and_gst(path):
    c, bid, slot, now = paid(path, 1, 1800, 3)                                    # starts in 30 minutes, 3 hours long
    amount = c.execute("SELECT amount FROM bookings WHERE id=?", (bid,)).fetchone()[0]
    f, e = rates(c, bid)
    kept = service.quote(f, e, "car", 1)["total"]
    t = service.cancel(c, bid, 1, now + 600)                                      # 10 minutes after paying: the 5-minute grace is over
    assert t["kind"] == "late" and t["kept"] == kept and t["refund"] == amount - kept > 0


def test_grace_period_after_paying_is_free_even_close_to_the_start(path):
    c, bid, slot, now = paid(path, 1, 1200, 2)                                    # starts in 20 minutes
    amount = c.execute("SELECT amount FROM bookings WHERE id=?", (bid,)).fetchone()[0]
    assert service.cancel(c, bid, 1, now + 120)["refund"] == amount               # 2 minutes after paying
    c2, bid2, _, now2 = paid(path, 2, 1200, 2, plate="KA01AB9999", slot=slot + 1)
    assert service.cancel(c2, bid2, 2, now2 + 400)["kind"] == "late"              # 6+ minutes later, inside the last hour: not free any more


def test_one_hour_booking_cancelled_late_gets_nothing_back(path):
    c, bid, _, now = paid(path, 1, 1800, 1)
    t = service.cancel(c, bid, 1, now + 900)
    assert t["kind"] == "late" and t["refund"] == 0 and t["kept"] > 0
    assert c.execute("SELECT status, refund_ref FROM bookings WHERE id=?", (bid,)).fetchone()[:] == ("cancelled", None)


def test_cannot_cancel_after_the_start_time(path):
    c, bid, _, now = paid(path, 1, 1800, 2)
    with pytest.raises(service.BookingError) as e:
        service.cancel(c, bid, 1, now + 1801)
    assert e.value.code == "too_late"
    assert c.execute("SELECT status FROM bookings WHERE id=?", (bid,)).fetchone()[0] == "paid"


def test_cancelling_twice_refunds_once(path, monkeypatch):
    calls = []
    real = payments.refund
    monkeypatch.setattr(payments, "refund", lambda *a: calls.append(a) or real(*a))
    c, bid, _, now = paid(path, 1, 5 * 3600, 2)
    assert service.cancel(c, bid, 1, now + 10) is not None
    assert service.cancel(c, bid, 1, now + 11) is None                            # a double tap or a retry
    assert len(calls) == 1


def test_only_the_owner_can_cancel_and_only_paid_bookings(path):
    c, bid, slot, now = paid(path, 1, 5 * 3600, 2)
    with pytest.raises(service.BookingError) as e:
        service.cancel(c, bid, 2, now + 10)
    assert e.value.code == "not_found"
    held = service.create_hold(c, 3, slot + 5, "car", now + 5 * 3600, 1, now)
    with pytest.raises(service.BookingError) as e:
        service.cancel(c, held, 3, now + 10)
    assert e.value.code == "not_paid"


def test_cancel_terms_shown_before_cancelling(path):
    c, bid, _, now = paid(path, 1, 5 * 3600, 2)
    b = dict(c.execute("""SELECT b.*, m.first_hour_rate f, m.extra_hour_rate e FROM bookings b JOIN slots s ON s.id=b.slot_id JOIN zones z ON z.id=s.zone_id
        JOIN parking_lots l ON l.id=z.lot_id JOIN malls m ON m.id=l.mall_id WHERE b.id=?""", (bid,)).fetchone())
    t = service.cancel_terms(b, now)
    assert t["kind"] == "free" and t["free_until"] == b["start_ts"] - 3600 and t["can_cancel"]
    assert service.cancel_terms(b, b["start_ts"] - 1800)["kind"] == "late"
    assert service.cancel_terms(b, b["start_ts"] + 1)["kind"] == "closed"
