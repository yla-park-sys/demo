import io, os, re, secrets, threading, time
from datetime import datetime, timezone
from functools import wraps
import segno
from flask import Flask, Response, g, jsonify, request, send_from_directory
from . import db, features, mailer, notify, otp, plates, service
from .adapters import ADAPTERS, start_simulator
from .catalogue import METROS

STATIC = os.path.join(db.ROOT, "static")


def create_app(db_path=None, simulate=True):
    db.init_db(db_path)
    # The small notice at the bottom of every page. Set DEMO_NOTICE on the server to change it; set it to an empty value to hide it
    # (for example once real mall feeds are connected).
    notice = os.environ.get("DEMO_NOTICE", "Preview with simulated parking data").strip()
    demo_tools = os.environ.get("DEMO_MODE", "1") == "1"   # local default on; render.yaml sets it to 0 for the public site
    app = Flask(__name__, static_folder=STATIC, static_url_path="")
    if simulate:
        start_simulator(10)

        def sweeper():  # releases unpaid holds and sends waitlist alerts (reads are also timestamp-correct on their own)
            c = db.connect(db_path)
            while True:
                time.sleep(5)
                try:
                    service.expire_holds(c)
                    features.check_waitlists(c, ADAPTERS)
                except Exception as e:   # never let the background thread die
                    print("sweeper error:", e)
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
        service.check_not_too_far(start, now)
        vehicle = request.args.get("vehicle", "car")
        if vehicle not in service.MULT:
            raise service.BookingError("bad_request", "Vehicle must be car, bike or ev.", 400)
        return now, start, start + hours * 3600, hours, vehicle

    def booking_json(bid):
        r = g.db.execute("""SELECT b.*, s.label slot_label, z.name zone_name, m.name mall_name, m.area mall_area, m.slug mall_slug, m.lat mall_lat, m.lng mall_lng,
            m.first_hour_rate f, m.extra_hour_rate e
            FROM bookings b JOIN slots s ON s.id=b.slot_id JOIN zones z ON z.id=s.zone_id
            JOIN parking_lots l ON l.id=z.lot_id JOIN malls m ON m.id=l.mall_id WHERE b.id=?""", (bid,)).fetchone()
        d = {k: r[k] for k in ("id", "code", "status", "slot_id", "slot_label", "zone_name", "mall_name", "mall_area", "mall_slug", "mall_lat", "mall_lng",
                               "vehicle_type", "vehicle_no", "start_ts", "end_ts", "amount", "payment_ref")}
        d["cancelled_at"], d["refund_amount"] = r["cancelled_at"], r["refund_amount"]
        d["cancel"] = service.cancel_terms(r, time.time()) if r["status"] == "paid" else None
        d["hold_seconds_left"] = max(0, round(r["hold_expires_at"] - time.time())) if r["status"] == "held" else 0
        return d

    def with_geo(a, m):
        a["lat"], a["lng"], a["city"] = m["lat"], m["lng"], m["city"]
        a["directions_url"] = f"https://www.google.com/maps/dir/?api=1&destination={m['lat']},{m['lng']}"
        return a

    # ---------- pages / health ----------
    @app.get("/")
    def index():
        # The script and stylesheet links carry a version (their file times), so a new deploy is picked up at once
        # instead of the browser mixing an old saved script with the new server.
        html = open(os.path.join(STATIC, "index.html"), encoding="utf-8").read()
        for f in ("app.js", "style.css"):
            v = int(os.path.getmtime(os.path.join(STATIC, f)))
            html = html.replace(f'"/{f}"', f'"/{f}?v={v}"')
        return Response(html, mimetype="text/html")

    @app.after_request
    def cache_rules(resp):
        p = request.path
        if p.startswith("/vendor/"):
            resp.headers["Cache-Control"] = "public, max-age=604800"      # the bundled map library never changes
        elif p.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        else:
            resp.headers["Cache-Control"] = "no-cache"                    # always check with the server (a cheap 304 when unchanged)
        return resp

    @app.get("/api/health")
    def health():
        return jsonify(ok=True, time=time.time())

    # ---------- auth ----------
    def client_ip():   # behind Render's proxy the LAST entry is the one the proxy added, so it can't be faked by the visitor
        return (request.headers.get("X-Forwarded-For", "").split(",")[-1].strip() or request.remote_addr or "?")

    @app.post("/api/auth/request-otp")
    def request_otp():
        r = otp.request_code(g.db, (request.json or {}).get("email"), client_ip())
        return jsonify(**{k: v for k, v in r.items() if v is not None})

    @app.post("/api/auth/verify")
    def verify():
        j = request.json or {}
        email = otp.verify_code(g.db, j.get("email"), j.get("otp"))
        token = secrets.token_urlsafe(24)
        g.db.execute("BEGIN IMMEDIATE")
        u = g.db.execute("SELECT id FROM users WHERE lower(email)=?", (email,)).fetchone()
        if u:
            g.db.execute("UPDATE users SET token=? WHERE id=?", (token, u["id"]))
        else:
            g.db.execute("INSERT INTO users(email,token,created_at) VALUES(?,?,?)", (email, token, time.time()))
        g.db.execute("COMMIT")
        u = g.db.execute("SELECT * FROM users WHERE lower(email)=?", (email,)).fetchone()
        return jsonify(token=token, **features.profile_json(u))

    @app.get("/api/me")
    @auth
    def me():
        return jsonify(features.profile_json(g.user))

    @app.put("/api/me")
    @auth
    def update_me():
        features.save_profile(g.db, g.user, request.json or {})
        return jsonify(features.profile_json(g.db.execute("SELECT * FROM users WHERE id=?", (g.user["id"],)).fetchone()))

    # ---------- saved vehicles ----------
    @app.get("/api/me/vehicles")
    @auth
    def vehicles():
        return jsonify(vehicles=features.list_vehicles(g.db, g.user["id"]))

    @app.post("/api/me/vehicles")
    @auth
    def add_vehicle():
        j = request.json or {}
        features.add_vehicle(g.db, g.user["id"], j.get("plate"), j.get("vehicle_type", "car"), j.get("label"), j.get("model"), j.get("colour"))
        return jsonify(vehicles=features.list_vehicles(g.db, g.user["id"])), 201

    @app.delete("/api/me/vehicles/<int:vid>")
    @auth
    def delete_vehicle(vid):
        features.delete_vehicle(g.db, g.user["id"], vid)
        return jsonify(vehicles=features.list_vehicles(g.db, g.user["id"]))

    # ---------- waitlist alerts + notifications ----------
    @app.post("/api/malls/<slug>/waitlist")
    @auth
    def join_waitlist(slug):
        m = g.db.execute("SELECT * FROM malls WHERE slug=?", (slug,)).fetchone()
        if not m:
            return fail("Mall not found.", 404, "not_found")
        features.join_waitlist(g.db, g.user["id"], m, ADAPTERS[slug], (request.json or {}).get("vehicle", "car"))
        return jsonify(waitlist=features.list_waitlist(g.db, g.user["id"])), 201

    @app.delete("/api/malls/<slug>/waitlist")
    @auth
    def leave_waitlist(slug):
        m = g.db.execute("SELECT id FROM malls WHERE slug=?", (slug,)).fetchone()
        if not m:
            return fail("Mall not found.", 404, "not_found")
        features.leave_waitlist(g.db, g.user["id"], m["id"])
        return jsonify(waitlist=features.list_waitlist(g.db, g.user["id"]))

    @app.get("/api/me/waitlist")
    @auth
    def my_waitlist():
        return jsonify(waitlist=features.list_waitlist(g.db, g.user["id"]))

    @app.get("/api/me/notifications")
    @auth
    def notifications():
        features.check_waitlists(g.db, ADAPTERS)   # also checked here, so alerts work without the background thread
        items, unread = features.list_notifications(g.db, g.user["id"])
        return jsonify(notifications=items, unread=unread)

    @app.post("/api/me/notifications/read")
    @auth
    def read_notifications():
        features.mark_notifications_read(g.db, g.user["id"])
        return jsonify(ok=True)

    # ---------- malls ----------
    @app.get("/api/directory")
    def directory():
        """Light list of every mall (no availability): the app uses it to search by name, area or city and to find the nearest city."""
        rows = g.db.execute("SELECT slug,name,area,city,lat,lng FROM malls ORDER BY id").fetchall()
        cities = list(dict.fromkeys(r["city"] for r in rows))
        return jsonify(malls=[dict(r) for r in rows], cities=cities, metros=[c for c in cities if c in METROS])

    @app.get("/api/cities/<path:city>/summary")
    def city_summary(city):
        """Free spots across EVERY mall in one city (the home page only draws a few of them, so it cannot add them up itself)."""
        now, start, end, hours, vehicle = window()
        rows = [m for m in g.db.execute("SELECT * FROM malls ORDER BY id") if m["city"].lower() == city.strip().lower()]
        if not rows:
            return jsonify(error="no_such_city", message="We don't have malls in that city yet."), 404
        av = [service.mall_availability(g.db, m, ADAPTERS[m["slug"]], start, end, now) for m in rows]
        live = [a for a in av if a["feed_ok"]]       # a mall we cannot reach is left out: its old numbers are not "free right now"
        return jsonify(city=rows[0]["city"], malls=len(av), live_malls=len(live), feeds_down=len(av) - len(live),
                       free=sum(a["free"] for a in live), total=sum(a["total"] for a in live), server_time=now)

    @app.get("/api/malls")
    def malls():
        now, start, end, hours, vehicle = window()
        q = (request.args.get("q") or "").strip().lower().split()          # every word must appear in name, area or city
        only = {x for x in (request.args.get("slugs") or "").split(",") if x}   # the app asks only for the malls it is showing
        out = []
        for m in g.db.execute("SELECT * FROM malls ORDER BY id"):
            hay = f"{m['name']} {m['area']} {m['city']}".lower()
            if (q and not all(w in hay for w in q)) or (only and m["slug"] not in only):
                continue
            a = service.mall_availability(g.db, m, ADAPTERS[m["slug"]], start, end, now)
            a["first_hour_rate"] = service.quote(m["first_hour_rate"], m["extra_hour_rate"], vehicle, 1)["first_hour"]
            b = features.busy_hint(m["slug"], start)
            a["busy"] = {"level": b["level"], "text": b["text"]}
            out.append(with_geo(a, m))
        return jsonify(malls=out, server_time=now)

    @app.get("/api/malls/<slug>/zones")
    def zones(slug):
        now, start, end, hours, vehicle = window()
        m = g.db.execute("SELECT * FROM malls WHERE slug=?", (slug,)).fetchone()
        if not m:
            return fail("Mall not found.", 404, "not_found")
        ad = ADAPTERS[slug]
        return jsonify(availability=with_geo(service.mall_availability(g.db, m, ad, start, end, now), m),
                       zones=service.zone_view(g.db, m, ad, start, end, vehicle, now),
                       quote=service.quote(m["first_hour_rate"], m["extra_hour_rate"], vehicle, hours),
                       start=start, end=end, hours=hours, vehicle=vehicle)

    @app.get("/api/malls/<slug>/busy")
    def busy(slug):
        now, start, end, hours, vehicle = window()
        if not g.db.execute("SELECT 1 FROM malls WHERE slug=?", (slug,)).fetchone():
            return fail("Mall not found.", 404, "not_found")
        return jsonify(features.busy_hint(slug, start))

    # ---------- booking ----------
    @app.post("/api/holds")
    @auth
    def hold():
        if not g.user["name"]:
            return fail("Please add your name to continue.", 403, "profile_incomplete")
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
        ok = plates.parse((request.json or {}).get("vehicle_no", ""))
        if not ok:
            return fail(plates.MESSAGE, 400, "bad_plate")
        vno = ok[1]
        newly_paid = service.pay(g.db, bid, g.user["id"], vno)
        out = booking_json(bid)
        if newly_paid and g.user["email"] and notify.should_send():       # confirmation email: once, in the background, never blocks or breaks a booking
            mailer.in_background(notify.send_confirmation, g.user["email"], dict(out), g.user["name"])
        out["vehicle_saved"] = False
        if (request.json or {}).get("save_vehicle"):
            try:
                features.add_vehicle(g.db, g.user["id"], vno, out["vehicle_type"])
                out["vehicle_saved"] = True
            except service.BookingError:
                pass   # payment already went through; a full vehicle list must not turn that into an error
        return jsonify(out)

    @app.post("/api/bookings/<int:bid>/cancel")
    @auth
    def cancel_booking(bid):
        terms = service.cancel(g.db, bid, g.user["id"])
        out = booking_json(bid)
        if terms is not None and g.user["email"] and notify.should_send():       # cancellation email: once, in the background
            mailer.in_background(notify.send_cancellation, g.user["email"], dict(out), g.user["name"])
        out["just_cancelled"] = terms is not None
        return jsonify(out)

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
        # Confirmed (paid) and cancelled bookings are listed. Unpaid holds live on the booking page and never show up here.
        ids = [r[0] for r in g.db.execute("SELECT id FROM bookings WHERE user_id=? AND status IN ('paid','cancelled') ORDER BY start_ts DESC", (g.user["id"],))]
        return jsonify(bookings=[booking_json(i) for i in ids], server_time=time.time())

    @app.get("/api/qr/<code>.svg")
    def qr(code):
        buf = io.BytesIO()
        segno.make(f"YAHALAGAO:{code}", error="m").save(buf, kind="svg", scale=8, border=2, dark="#263238")
        return Response(buf.getvalue(), mimetype="image/svg+xml")

    @app.get("/api/config")
    def config():
        return jsonify(demo_tools=demo_tools, notice=notice)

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
