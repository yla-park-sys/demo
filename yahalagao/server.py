import io, os, re, secrets, threading, time
from datetime import datetime, timezone
from functools import wraps
import segno
from flask import Flask, Response, g, jsonify, request, send_from_directory
from . import db, service
from .adapters import ADAPTERS, start_simulator

STATIC = os.path.join(db.ROOT, "static")
DEMO_OTP = "123456"


def create_app(db_path=None, simulate=True):
    db.init_db(db_path)
    demo_tools = os.environ.get("DEMO_MODE", "1") == "1"   # local default on; render.yaml sets it to 0 for the public site
    app = Flask(__name__, static_folder=STATIC, static_url_path="")
    if simulate:
        start_simulator(10)

        def sweeper():  # releases unpaid holds automatically (reads are also timestamp-correct on their own)
            c = db.connect(db_path)
            while True:
                time.sleep(15)
                service.expire_holds(c)
        threading.Thread(target=sweeper, daemon=True, name="hold-sweeper").start()

    @app.before_request
    def _open():
        g.db = db.connect(db_path)

    @app.teardown_request
    def _close(_):
        c = g.pop("db", None)
        if c:
            c.close()

    @app.errorhandler(service.BookingError)
    def _err(e):
        return jsonify(error=e.code, message=e.message), e.status

    def fail(msg, status=400, code="bad_request"):
        return jsonify(error=code, message=msg), status

    def auth(f):
        @wraps(f)
        def w(*a, **k):
            h = request.headers.get("Authorization", "")
            u = g.db.execute("SELECT * FROM users WHERE token=?", (h[7:],)).fetchone() if h.startswith("Bearer ") else None
            if not u:
                return fail("Please log in to continue.", 401, "unauthorized")
            g.user = u
            return f(*a, **k)
        return w

    def window():
        now = time.time()
        raw = request.args.get("start")
        try:
            start = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp() if raw else now
        except ValueError:
            raise service.BookingError("bad_request", "Invalid start time.", 400)
        try:
            hours = int(request.args.get("hours", 1))
        except ValueError:
            hours = 1
        hours = max(1, min(12, hours))
        vehicle = request.args.get("vehicle", "car")
        if vehicle not in service.MULT:
            raise service.BookingError("bad_request", "Vehicle must be car, bike or ev.", 400)
        return now, start, start + hours * 3600, hours, vehicle

    def booking_json(bid):
        r = g.db.execute("""SELECT b.*, s.label slot_label, z.name zone_name, m.name mall_name, m.area mall_area, m.slug mall_slug
            FROM bookings b JOIN slots s ON s.id=b.slot_id JOIN zones z ON z.id=s.zone_id
            JOIN parking_lots l ON l.id=z.lot_id JOIN malls m ON m.id=l.mall_id WHERE b.id=?""", (bid,)).fetchone()
        d = {k: r[k] for k in ("id", "code", "status", "slot_id", "slot_label", "zone_name", "mall_name", "mall_area", "mall_slug",
                               "vehicle_type", "vehicle_no", "start_ts", "end_ts", "amount", "payment_ref")}
        d["hold_seconds_left"] = max(0, round(r["hold_expires_at"] - time.time())) if r["status"] == "held" else 0
        return d

    # ---------- pages / health ----------
    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/api/health")
    def health():
        return jsonify(ok=True, time=time.time())

    # ---------- auth ----------
    @app.post("/api/auth/request-otp")
    def request_otp():
        phone = re.sub(r"\D", "", (request.json or {}).get("phone", ""))[-10:]
        if len(phone) != 10:
            return fail("Enter a 10-digit mobile number.")
        # DEMO: no SMS is sent. Plug an SMS provider in here (e.g. MSG91/Twilio) and drop demo_otp.
        return jsonify(sent=True, demo_otp=DEMO_OTP)

    @app.post("/api/auth/verify")
    def verify():
        j = request.json or {}
        phone = re.sub(r"\D", "", j.get("phone", ""))[-10:]
        if len(phone) != 10 or j.get("otp") != DEMO_OTP:
            return fail("That OTP is not right. Demo OTP is 123456.", 401, "bad_otp")
        token = secrets.token_urlsafe(24)
        g.db.execute("INSERT INTO users(phone,token,created_at) VALUES(?,?,?) ON CONFLICT(phone) DO UPDATE SET token=excluded.token",
                     (phone, token, time.time()))
        return jsonify(token=token, phone=phone)

    # ---------- malls ----------
    @app.get("/api/malls")
    def malls():
        now, start, end, hours, vehicle = window()
        q = (request.args.get("q") or "").strip().lower()
        out = []
        for m in g.db.execute("SELECT * FROM malls ORDER BY distance_km"):
            if q and q not in f"{m['name']} {m['area']}".lower():
                continue
            a = service.mall_availability(g.db, m, ADAPTERS[m["slug"]], start, end, now)
            a["first_hour_rate"] = service.quote(m["first_hour_rate"], m["extra_hour_rate"], vehicle, 1)["first_hour"]
            out.append(a)
        return jsonify(malls=out, server_time=now)

    @app.get("/api/malls/<slug>/zones")
    def zones(slug):
        now, start, end, hours, vehicle = window()
        m = g.db.execute("SELECT * FROM malls WHERE slug=?", (slug,)).fetchone()
        if not m:
            return fail("Mall not found.", 404, "not_found")
        ad = ADAPTERS[slug]
        return jsonify(availability=service.mall_availability(g.db, m, ad, start, end, now),
                       zones=service.zone_view(g.db, m, ad, start, end, vehicle, now),
                       quote=service.quote(m["first_hour_rate"], m["extra_hour_rate"], vehicle, hours),
                       start=start, end=end, hours=hours, vehicle=vehicle)

    # ---------- booking ----------
    @app.post("/api/holds")
    @auth
    def hold():
        j = request.json or {}
        now = time.time()
        try:
            slot_id, hours = int(j["slot_id"]), int(j.get("hours", 1))
            start = datetime.fromisoformat(j["start"].replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError, TypeError, AttributeError):
            return fail("slot_id, start and hours are required.")
        vehicle = j.get("vehicle", "car")
        row = g.db.execute("""SELECT m.* FROM slots s JOIN zones z ON z.id=s.zone_id JOIN parking_lots l ON l.id=z.lot_id
                              JOIN malls m ON m.id=l.mall_id WHERE s.id=?""", (slot_id,)).fetchone()
        if not row:
            return fail("Slot not found.", 404, "not_found")
        # Bays the mall itself reports as occupied can't be booked either.
        cells = [c for z in service.zone_view(g.db, row, ADAPTERS[row["slug"]], start, start + hours * 3600, vehicle, now)
                 for c in z["slots"]]
        if any(c["id"] == slot_id and c["state"] == "taken" for c in cells):
            return fail("Someone just took that slot. Pick another one.", 409, "slot_taken")
        bid = service.create_hold(g.db, g.user["id"], slot_id, vehicle, start, hours, now)
        return jsonify(booking_json(bid)), 201

    @app.post("/api/bookings/<int:bid>/pay")
    @auth
    def pay(bid):
        vno = re.sub(r"[^A-Z0-9 ]", "", str((request.json or {}).get("vehicle_no", "")).upper()).strip()
        if len(vno.replace(" ", "")) < 4:
            return fail("Enter your vehicle number.")
        service.pay(g.db, bid, g.user["id"], vno)
        return jsonify(booking_json(bid))

    @app.post("/api/bookings/<int:bid>/release")
    @auth
    def release(bid):
        service.release(g.db, bid, g.user["id"])
        return jsonify(ok=True)

    @app.get("/api/bookings/<int:bid>")
    @auth
    def booking(bid):
        if not g.db.execute("SELECT 1 FROM bookings WHERE id=? AND user_id=?", (bid, g.user["id"])).fetchone():
            return fail("Booking not found.", 404, "not_found")
        return jsonify(booking_json(bid))

    @app.get("/api/me/bookings")
    @auth
    def my_bookings():
        # Only confirmed (paid) bookings are listed. Unpaid holds live on the booking page and never show up here.
        ids = [r[0] for r in g.db.execute("SELECT id FROM bookings WHERE user_id=? AND status='paid' ORDER BY start_ts DESC", (g.user["id"],))]
        return jsonify(bookings=[booking_json(i) for i in ids], server_time=time.time())

    @app.get("/api/qr/<code>.svg")
    def qr(code):
        buf = io.BytesIO()
        segno.make(f"YAHALAGAO:{code}", error="m").save(buf, kind="svg", scale=8, border=2, dark="#263238")
        return Response(buf.getvalue(), mimetype="image/svg+xml")

    @app.get("/api/config")
    def config():
        return jsonify(demo_tools=demo_tools)

    # ---------- demo only (404 unless DEMO_MODE=1) ----------
    @app.post("/api/demo/feed/<slug>/toggle")
    def toggle(slug):
        if not demo_tools:
            return fail("Not found.", 404, "not_found")
        a = ADAPTERS.get(slug)
        if not a:
            return fail("Unknown mall.", 404, "not_found")
        a.down = not a.down
        return jsonify(slug=slug, down=a.down)

    return app
