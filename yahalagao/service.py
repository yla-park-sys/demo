import hashlib, secrets, time
from .adapters.base import FeedDown
from . import payments

HOLD_SECONDS = 600
BOOKING_FEE = 15
GST_RATE = 0.18
MULT = {"car": 1.0, "bike": 0.5, "ev": 1.2}
# A booking blocks a slot if it is paid, or held and the hold has not run out. Needs alias `b` and one `now` param.
ACTIVE = "(b.status='paid' OR (b.status='held' AND b.hold_expires_at>?))"


class BookingError(Exception):
    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def quote(first_rate, extra_rate, vehicle, hours):
    m = MULT[vehicle]
    first, extra_rate = round(first_rate * m), round(extra_rate * m)
    parking = first + extra_rate * (hours - 1)
    gst = round((parking + BOOKING_FEE) * GST_RATE)
    return {"first_hour": first, "extra_hours": hours - 1, "extra_rate": extra_rate, "parking": parking,
            "fee": BOOKING_FEE, "gst": gst, "total": parking + BOOKING_FEE + gst}


def status_for(pct):
    if pct >= 0.30:
        return "Plenty", "plenty"
    if pct >= 0.10:
        return "Filling fast", "filling"
    return "Almost full", "full"


def expire_holds(conn, now=None):
    now = now or time.time()
    return conn.execute("UPDATE bookings SET status='expired' WHERE status='held' AND hold_expires_at<=?", (now,)).rowcount


def _snapshot(adapter):
    try:
        return adapter.get_availability(), True
    except FeedDown:
        return adapter.last_known(), False


def mall_availability(conn, mall, adapter, start, end, now):
    """Availability shown = mall's reported free count minus active reservations for the window."""
    snap, ok = _snapshot(adapter)
    reserved = conn.execute(f"""SELECT COUNT(*) FROM bookings b JOIN slots s ON s.id=b.slot_id JOIN zones z ON z.id=s.zone_id
        JOIN parking_lots l ON l.id=z.lot_id WHERE l.mall_id=? AND {ACTIVE} AND b.start_ts<? AND b.end_ts>?""",
                            (mall["id"], now, end, start)).fetchone()[0]
    free = max(0, snap["free"] - reserved)
    pct = free / snap["total"] if snap["total"] else 0
    label, key = status_for(pct)
    return {"slug": mall["slug"], "name": mall["name"], "area": mall["area"],
            "free": free, "total": snap["total"], "reserved": reserved, "pct": round(pct, 3),
            "status": label, "status_key": key, "feed_ok": ok, "age_sec": round(now - snap["updated_at"]),
            "message": None if ok else f"Live feed from {mall['name']} is temporarily unavailable. Showing the last known numbers."}


def zone_view(conn, mall, adapter, start, end, vehicle, now):
    snap, ok = _snapshot(adapter)
    snapz = {z["name"]: z for z in snap["zones"]}
    reserved = {r[0] for r in conn.execute(f"""SELECT b.slot_id FROM bookings b JOIN slots s ON s.id=b.slot_id
        JOIN zones z ON z.id=s.zone_id JOIN parking_lots l ON l.id=z.lot_id
        WHERE l.mall_id=? AND {ACTIVE} AND b.start_ts<? AND b.end_ts>?""", (mall["id"], now, end, start))}
    out = []
    for z in conn.execute("""SELECT z.* FROM zones z JOIN parking_lots l ON l.id=z.lot_id WHERE l.mall_id=?
                             ORDER BY z.level_order""", (mall["id"],)):
        slots = conn.execute("SELECT * FROM slots WHERE zone_id=? ORDER BY label", (z["id"],)).fetchall()
        sz = snapz.get(z["name"], {"total": 0, "free": 0})
        occ = (sz["total"] - sz["free"]) / sz["total"] if sz["total"] else 1
        # Mall-reported occupancy is spread over the bays nobody has reserved, in a stable (hash) order.
        cand = sorted((s for s in slots if s["id"] not in reserved),
                      key=lambda s: hashlib.md5(f"{mall['slug']}{s['label']}".encode()).hexdigest())
        mall_taken = {s["id"] for s in cand[:round(occ * len(slots))]}
        cells = [{"id": s["id"], "label": s["label"],
                  "state": "taken" if (s["id"] in reserved or s["id"] in mall_taken) else "free"}
                 for s in slots if s["kind"] == vehicle]
        out.append({"id": z["id"], "name": z["name"], "slots": cells,
                    "free_slots": sum(c["state"] == "free" for c in cells), "total_slots": len(cells)})
    return out


MAX_ADVANCE_DAYS = 5          # nobody can book or look at availability more than this far ahead


# ---- cancellation policy (one place to change it)
FREE_CANCEL_MINUTES = 60      # free (full refund) until this long before the start time
GRACE_MINUTES = 5             # ...and always free in the first minutes after paying, whatever the start time
# Cancelling later than that, but before the start, refunds everything except the first hour (with its fee and GST).
# Once the booking has started it can't be cancelled.


def cancel_terms(b, now):
    """What would happen if this paid booking were cancelled now. b needs: status, start_ts, amount, paid_at, vehicle_type, f, e (mall rates)."""
    start = b["start_ts"]
    free_until = start - FREE_CANCEL_MINUTES * 60
    if b["paid_at"]:
        free_until = max(free_until, b["paid_at"] + GRACE_MINUTES * 60)
    free_until = min(free_until, start)
    if b["status"] != "paid":
        return {"can_cancel": False, "kind": "none", "refund": 0, "kept": 0, "free_until": free_until}
    if now >= start:
        return {"can_cancel": False, "kind": "closed", "refund": 0, "kept": b["amount"], "free_until": free_until}
    if now <= free_until:
        return {"can_cancel": True, "kind": "free", "refund": b["amount"], "kept": 0, "free_until": free_until}
    kept = min(b["amount"], quote(b["f"], b["e"], b["vehicle_type"], 1)["total"])
    return {"can_cancel": True, "kind": "late", "refund": b["amount"] - kept, "kept": kept, "free_until": free_until}


def cancel(conn, booking_id, user_id, now=None):
    """Cancel a paid booking and refund according to the policy. Returns the terms that were applied, or None when it was
    already cancelled (so a double tap or a retry never refunds twice). The slot is free again at once because only
    'paid' and live 'held' bookings block a slot."""
    now = now or time.time()
    conn.execute("BEGIN IMMEDIATE")
    try:
        b = conn.execute("""SELECT b.*, m.first_hour_rate f, m.extra_hour_rate e FROM bookings b JOIN slots s ON s.id=b.slot_id
            JOIN zones z ON z.id=s.zone_id JOIN parking_lots l ON l.id=z.lot_id JOIN malls m ON m.id=l.mall_id
            WHERE b.id=? AND b.user_id=?""", (booking_id, user_id)).fetchone()
        if not b:
            raise BookingError("not_found", "Booking not found.", 404)
        if b["status"] == "cancelled":
            conn.execute("COMMIT")
            return None
        t = cancel_terms(b, now)
        if b["status"] != "paid":
            raise BookingError("not_paid", "Only a confirmed booking can be cancelled.", 409)
        if not t["can_cancel"]:
            raise BookingError("too_late", "This booking has already started, so it can't be cancelled.", 409)
        ref = payments.refund(booking_id, t["refund"], b["payment_ref"])
        conn.execute("UPDATE bookings SET status='cancelled', cancelled_at=?, refund_amount=?, refund_ref=? WHERE id=?",
                     (now, t["refund"], ref, booking_id))
        conn.execute("COMMIT")
        return t
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def check_not_too_far(start_ts, now):
    if start_ts > now + MAX_ADVANCE_DAYS * 86400:
        raise BookingError("too_far", f"You can book up to {MAX_ADVANCE_DAYS} days ahead. Pick an earlier date.", 400)


def create_hold(conn, user_id, slot_id, vehicle, start_ts, hours, now=None):
    """Hold a slot for HOLD_SECONDS. Safe against double booking:
    BEGIN IMMEDIATE takes SQLite's write lock before we check for overlaps, so two requests can never
    both see the slot as free and both insert."""
    now = now or time.time()
    if vehicle not in MULT or not 1 <= hours <= 12:
        raise BookingError("bad_request", "Invalid vehicle type or duration.", 400)
    if start_ts < now - 300:
        raise BookingError("past_time", "Arrival time is in the past.", 400)
    check_not_too_far(start_ts, now)
    end_ts = start_ts + hours * 3600
    conn.execute("BEGIN IMMEDIATE")
    try:
        slot = conn.execute("""SELECT s.id, s.kind, m.first_hour_rate f, m.extra_hour_rate e FROM slots s
            JOIN zones z ON z.id=s.zone_id JOIN parking_lots l ON l.id=z.lot_id JOIN malls m ON m.id=l.mall_id
            WHERE s.id=?""", (slot_id,)).fetchone()
        if not slot:
            raise BookingError("not_found", "Slot not found.", 404)
        if slot["kind"] != vehicle:
            raise BookingError("wrong_slot_type", f"That bay is not for a {vehicle}.", 400)
        clash = conn.execute(f"SELECT 1 FROM bookings b WHERE b.slot_id=? AND {ACTIVE} AND b.start_ts<? AND b.end_ts>?",
                             (slot_id, now, end_ts, start_ts)).fetchone()
        if clash:
            raise BookingError("slot_taken", "Someone just took that slot. Pick another one.")
        conn.execute("UPDATE bookings SET status='released' WHERE user_id=? AND status='held'", (user_id,))
        amount = quote(slot["f"], slot["e"], vehicle, hours)["total"]
        code = "YHL-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
        bid = conn.execute("""INSERT INTO bookings(code,user_id,slot_id,vehicle_type,start_ts,end_ts,status,hold_expires_at,amount,created_at)
            VALUES(?,?,?,?,?,?,'held',?,?,?)""", (code, user_id, slot_id, vehicle, start_ts, end_ts, now + HOLD_SECONDS, amount, now)).lastrowid
        conn.execute("COMMIT")
        return bid
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def pay(conn, booking_id, user_id, vehicle_no, now=None):
    now = now or time.time()
    conn.execute("BEGIN IMMEDIATE")
    try:
        b = conn.execute("SELECT * FROM bookings WHERE id=? AND user_id=?", (booking_id, user_id)).fetchone()
        if not b:
            raise BookingError("not_found", "Booking not found.", 404)
        if b["status"] == "paid":
            conn.execute("COMMIT")
            return False                      # already paid earlier: nothing new happened
        if b["status"] != "held" or b["hold_expires_at"] <= now:
            conn.execute("UPDATE bookings SET status='expired' WHERE id=? AND status='held'", (booking_id,))
            conn.execute("COMMIT")
            raise BookingError("hold_expired", "Your 10-minute hold ran out. Pick a slot again.", 410)
        # One vehicle cannot be in two places: refuse if this vehicle number already has a paid booking
        # overlapping this time (any mall, any slot). Spaces are ignored: "KA 01 AB 1234" == "KA01AB1234".
        plate = "".join(ch for ch in vehicle_no.upper() if ch.isalnum())
        other = conn.execute("""SELECT m.name mall, z.name zone, s.label slot FROM bookings x
            JOIN slots s ON s.id=x.slot_id JOIN zones z ON z.id=s.zone_id JOIN parking_lots l ON l.id=z.lot_id
            JOIN malls m ON m.id=l.mall_id
            WHERE x.id!=? AND x.status='paid' AND REPLACE(UPPER(x.vehicle_no),' ','')=? AND x.start_ts<? AND x.end_ts>?""",
                             (booking_id, plate, b["end_ts"], b["start_ts"])).fetchone()
        if other:
            # This booking cannot happen: release the hold now so the slot is free again and nothing stays "pending".
            conn.execute("UPDATE bookings SET status='released' WHERE id=?", (booking_id,))
            conn.execute("COMMIT")
            raise BookingError("vehicle_busy", f"Vehicle {vehicle_no} already has a booking for this time "
                               f"({other['mall']}, {other['zone']} {other['slot']}). One vehicle can't be in two places.")
        ref = payments.charge(booking_id, b["amount"])
        conn.execute("UPDATE bookings SET status='paid', vehicle_no=?, payment_ref=?, paid_at=? WHERE id=?", (vehicle_no, ref, now, booking_id))
        conn.execute("COMMIT")
        return True                           # newly paid just now
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def release(conn, booking_id, user_id):
    conn.execute("UPDATE bookings SET status='released' WHERE id=? AND user_id=? AND status='held'", (booking_id, user_id))
