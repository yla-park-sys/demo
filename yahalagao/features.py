"""Profile checks, saved vehicles, waitlist alerts, in-app notifications and busy-time hints."""
import math, re, time
from datetime import datetime, timedelta, timezone
from .service import BookingError, MULT, mall_availability

IST = timezone(timedelta(hours=5, minutes=30))   # the malls are in Bengaluru
MAX_VEHICLES = 10


# ---------------------------------------------------------------- profile
def clean_name(raw):
    name = re.sub(r"[\x00-\x1f<>]", "", str(raw or ""))
    name = re.sub(r"\s+", " ", name).strip()
    if not 2 <= len(name) <= 60 or not any(ch.isalpha() for ch in name):
        raise BookingError("bad_name", "Enter your name (2 to 60 characters).", 400)
    return name


def clean_email(raw):
    email = str(raw or "").strip().lower()
    if not email:
        return None
    if len(email) > 120 or not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", email):
        raise BookingError("bad_email", "That email address doesn't look right.", 400)
    return email


def clean_text(raw, maxlen, what="That field"):
    t = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f<>]", "", str(raw or ""))).strip()
    if len(t) > maxlen:
        raise BookingError("too_long", f"{what} is too long (up to {maxlen} characters).", 400)
    return t


def clean_dl(raw):
    """Driving licence number: letters and digits only (spaces and hyphens are allowed when typing). Empty means 'none'."""
    key = re.sub(r"[\s\-]", "", str(raw or "")).upper()
    if not key:
        return None
    if not re.fullmatch(r"[A-Z0-9]{8,20}", key):
        raise BookingError("bad_dl", "That driving licence number doesn't look right (8 to 20 letters and digits).", 400)
    return key


def clean_expiry(raw):
    t = str(raw or "").strip()
    if not t:
        return None
    try:
        d = datetime.strptime(t, "%Y-%m-%d")
    except ValueError:
        raise BookingError("bad_expiry", "Enter the licence expiry date as day, month and year.", 400)
    if not 1990 <= d.year <= 2100:
        raise BookingError("bad_expiry", "That expiry date doesn't look right.", 400)
    return t


def clean_address(line, city, pincode):
    """Home address is all-or-nothing: either blank, or street line + city + 6-digit PIN code."""
    line, city, pin = clean_text(line, 120, "Address"), clean_text(city, 60, "City"), re.sub(r"\s", "", str(pincode or ""))
    if not (line or city or pin):
        return None, None, None
    if not (line and city and pin):
        raise BookingError("bad_address", "Fill in the address line, city and PIN code, or leave the address blank.", 400)
    if not re.fullmatch(r"[1-9][0-9]{5}", pin):
        raise BookingError("bad_pincode", "PIN code must be 6 digits.", 400)
    return line, city, pin


def mask(v):
    return None if not v else "\u2022" * max(0, len(v) - 4) + v[-4:]


def profile_json(u):
    """The licence number is never sent back in full: only its last 4 characters."""
    return {"phone": u["phone"], "name": u["name"], "email": u["email"], "profile_complete": bool(u["name"]),
            "dl_masked": mask(u["dl_number"]), "dl_expiry": u["dl_expiry"],
            "address": {"line": u["addr_line"], "city": u["addr_city"], "pincode": u["addr_pincode"]}}


def save_profile(conn, user, j):
    """Save name/email and the optional extras. A key that is left out stays as it was; an empty value clears it.
    Everything is checked before anything is written, so a bad field never half-saves."""
    sets = {"name": clean_name(j.get("name"))}
    if "email" in j:
        sets["email"] = clean_email(j["email"])
    if "dl_number" in j:
        sets["dl_number"] = clean_dl(j["dl_number"])
    if "dl_expiry" in j:
        sets["dl_expiry"] = clean_expiry(j["dl_expiry"])
    if any(k in j for k in ("address_line", "address_city", "address_pincode")):
        sets["addr_line"], sets["addr_city"], sets["addr_pincode"] = clean_address(
            j.get("address_line", user["addr_line"]), j.get("address_city", user["addr_city"]), j.get("address_pincode", user["addr_pincode"]))
    if "dl_number" in sets and sets["dl_number"] is None:
        sets["dl_expiry"] = None                                  # licence removed: its expiry goes too
    if (sets.get("dl_expiry", user["dl_expiry"])) and not sets.get("dl_number", user["dl_number"]):
        raise BookingError("bad_expiry", "Add your licence number too, or clear the expiry date.", 400)
    veh = j.get("vehicle") if isinstance(j.get("vehicle"), dict) else None
    if veh and str(veh.get("plate", "")).strip():
        clean_plate(veh["plate"])
        if veh.get("vehicle_type", "car") not in MULT:
            raise BookingError("bad_request", "Vehicle type must be car, bike or ev.", 400)
        clean_text(veh.get("model"), 40, "Make and model"); clean_text(veh.get("colour"), 20, "Colour")
    else:
        veh = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE users SET " + ", ".join(f"{k}=?" for k in sets) + " WHERE id=?", (*sets.values(), user["id"]))
        if veh:
            add_vehicle(conn, user["id"], veh["plate"], veh.get("vehicle_type", "car"), model=veh.get("model"), colour=veh.get("colour"))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


# ---------------------------------------------------------------- saved vehicles
def plate_key(raw):
    return re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())


def clean_plate(raw):
    key = plate_key(raw)
    if not 4 <= len(key) <= 12:
        raise BookingError("bad_plate", "Enter a valid vehicle number (4 to 12 letters and digits).", 400)
    shown = re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", "", str(raw).upper())).strip()
    return key, shown


def add_vehicle(conn, user_id, plate, vehicle_type, label=None, model=None, colour=None):
    if vehicle_type not in MULT:
        raise BookingError("bad_request", "Vehicle type must be car, bike or ev.", 400)
    key, shown = clean_plate(plate)
    label = re.sub(r"[\x00-\x1f<>]", "", str(label or "")).strip()[:30] or None
    model, colour = clean_text(model, 40, "Make and model") or None, clean_text(colour, 20, "Colour") or None
    row = conn.execute("SELECT id FROM vehicles WHERE user_id=? AND plate_key=?", (user_id, key)).fetchone()
    if row:   # same plate again: just refresh it, never a duplicate
        conn.execute("UPDATE vehicles SET plate=?, vehicle_type=?, label=COALESCE(?, label), model=COALESCE(?, model), colour=COALESCE(?, colour) WHERE id=?",
                     (shown, vehicle_type, label, model, colour, row["id"]))
        return row["id"]
    if conn.execute("SELECT COUNT(*) FROM vehicles WHERE user_id=?", (user_id,)).fetchone()[0] >= MAX_VEHICLES:
        raise BookingError("too_many", f"You can save up to {MAX_VEHICLES} vehicles. Remove one first.", 409)
    return conn.execute("INSERT INTO vehicles(user_id,plate,plate_key,vehicle_type,label,model,colour,created_at) VALUES(?,?,?,?,?,?,?,?)",
                        (user_id, shown, key, vehicle_type, label, model, colour, time.time())).lastrowid


def list_vehicles(conn, user_id):
    return [dict(id=r["id"], plate=r["plate"], vehicle_type=r["vehicle_type"], label=r["label"], model=r["model"], colour=r["colour"])
            for r in conn.execute("SELECT * FROM vehicles WHERE user_id=? ORDER BY id", (user_id,))]


def delete_vehicle(conn, user_id, vehicle_id):
    if not conn.execute("DELETE FROM vehicles WHERE id=? AND user_id=?", (vehicle_id, user_id)).rowcount:
        raise BookingError("not_found", "Vehicle not found.", 404)


# ---------------------------------------------------------------- waitlist + notifications
def join_waitlist(conn, user_id, mall, adapter, vehicle, now=None):
    now = now or time.time()
    if vehicle not in MULT:
        raise BookingError("bad_request", "Vehicle type must be car, bike or ev.", 400)
    a = mall_availability(conn, mall, adapter, now, now + 3600, now)
    if a["status_key"] != "full":
        raise BookingError("not_needed", f"{mall['name']} has {a['free']} spots free right now. You can book one straight away.", 409)
    row = conn.execute("SELECT id FROM waitlist WHERE user_id=? AND mall_id=? AND status='active'", (user_id, mall["id"])).fetchone()
    if row:
        conn.execute("UPDATE waitlist SET vehicle_type=? WHERE id=?", (vehicle, row["id"]))
        return row["id"]
    return conn.execute("INSERT INTO waitlist(user_id,mall_id,vehicle_type,status,created_at) VALUES(?,?,?,'active',?)",
                        (user_id, mall["id"], vehicle, now)).lastrowid


def leave_waitlist(conn, user_id, mall_id):
    conn.execute("UPDATE waitlist SET status='cancelled' WHERE user_id=? AND mall_id=? AND status='active'", (user_id, mall_id))


def list_waitlist(conn, user_id):
    return [dict(slug=r["slug"], name=r["name"], vehicle_type=r["vehicle_type"], since=r["created_at"])
            for r in conn.execute("""SELECT w.vehicle_type, w.created_at, m.slug, m.name FROM waitlist w
                JOIN malls m ON m.id=w.mall_id WHERE w.user_id=? AND w.status='active' ORDER BY w.id""", (user_id,))]


def check_waitlists(conn, adapters, now=None):
    """Notify everyone waiting on a mall that is no longer 'Almost full'. Returns how many alerts were sent.
    DEMO: alerts are in-app only. To send SMS / WhatsApp / push, call your provider where marked below."""
    now = now or time.time()
    rows = conn.execute("""SELECT w.id wid, w.user_id uid, m.* FROM waitlist w JOIN malls m ON m.id=w.mall_id
                           WHERE w.status='active'""").fetchall()
    seen, sent = {}, 0
    for r in rows:
        if r["slug"] not in seen:
            seen[r["slug"]] = mall_availability(conn, r, adapters[r["slug"]], now, now + 3600, now)
        a = seen[r["slug"]]
        if not a["feed_ok"] or a["status_key"] == "full":
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            if conn.execute("UPDATE waitlist SET status='notified', notified_at=? WHERE id=? AND status='active'",
                            (now, r["wid"])).rowcount:
                conn.execute("INSERT INTO notifications(user_id,kind,title,body,link,created_at) VALUES(?,?,?,?,?,?)",
                             (r["uid"], "waitlist", f"Spots opened at {r['name']}",
                              f"{a['free']} of {a['total']} spots are free now. Book before they fill up.",
                              f"#/book/{r['slug']}", now))
                sent += 1   # <-- plug an SMS / WhatsApp / push provider in here
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    return sent


def list_notifications(conn, user_id, limit=20):
    items = [dict(id=r["id"], title=r["title"], body=r["body"], link=r["link"], created_at=r["created_at"], unread=r["read_at"] is None)
             for r in conn.execute("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit))]
    unread = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL", (user_id,)).fetchone()[0]
    return items, unread


def mark_notifications_read(conn, user_id):
    conn.execute("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL", (time.time(), user_id))


# ---------------------------------------------------------------- busy-time hints
# DEMO: a typical weekly pattern generated from a formula (lunch and evening peaks, busier weekends, small malls fill faster).
# To use real data, record availability samples and replace typical_occupancy() with an average by weekday and hour.
MALL_FACTOR = {"phoenix-marketcity": 1.0, "vr-bengaluru": 0.85, "lulu-mall": 1.2}   # any other mall uses 1.0
OPEN_HOURS = range(10, 23)   # 10 am to 11 pm


def _bump(x, mu, sd, amp):
    return amp * math.exp(-((x - mu) ** 2) / (2 * sd * sd))


def typical_occupancy(slug, weekday, hour):
    weekend = weekday >= 5
    v = 0.12 + (0.06 if weekend else 0) + _bump(hour, 13.5, 1.6, 0.45 if weekend else 0.34) \
        + _bump(hour, 19.5, 2.0, 0.70 if weekend else 0.62) + (_bump(hour, 16.5, 1.8, 0.22) if weekend else 0)
    return max(0.05, min(0.99, v * MALL_FACTOR.get(slug, 1.0)))


def level_for(pct):
    return "Quiet" if pct < 40 else "Moderate" if pct < 65 else "Busy" if pct < 85 else "Very busy"


def hour_label(h):
    h = int(h)
    return f"{(h % 12) or 12} {'am' if h < 12 else 'pm'}"


def busy_hint(slug, start_ts):
    local = datetime.fromtimestamp(start_ts, IST)
    wd, hour = local.weekday(), local.hour
    day = [{"hour": h, "label": hour_label(h), "pct": round(typical_occupancy(slug, wd, h) * 100)} for h in OPEN_HOURS]
    for d in day:
        d["level"] = level_for(d["pct"])
    arr = round(typical_occupancy(slug, wd, local.hour + local.minute / 60) * 100)
    lvl = level_for(arr)
    when = "around " + hour_label(hour)
    text = {"Quiet": f"Usually quiet {when}. Easy to find a spot.",
            "Moderate": f"Usually moderately busy {when}.",
            "Busy": f"Usually busy {when}.",
            "Very busy": f"Usually very busy {when}. Spots go fast."}[lvl]
    better = None
    cands = [d for d in day if abs(d["hour"] - hour) <= 3 and d["pct"] <= arr - 15]
    if cands and lvl in ("Busy", "Very busy"):
        better = min(cands, key=lambda d: (d["pct"], abs(d["hour"] - hour)))
        text += f" Arriving around {better['label']} is usually easier."
    peak = max(day, key=lambda d: d["pct"])
    full_by = next((d["label"] for d in day if d["pct"] >= 90), None)
    return {"level": lvl, "pct": arr, "text": text, "better": better, "peak": {"label": peak["label"], "pct": peak["pct"]},
            "full_by": full_by, "arrival_hour": hour if hour in OPEN_HOURS else None, "hours": day,
            "note": "Typical pattern for this day of the week (demo estimate)."}
