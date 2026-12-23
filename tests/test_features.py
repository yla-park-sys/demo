import sqlite3, time
from datetime import datetime, timezone
import pytest
from yahalagao import db, features, service
from yahalagao.adapters.base import FeedDown
from yahalagao.server import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path / "f.db"), simulate=False)
    return app.test_client()


def login(cl, phone="9000000001", name="Asha Rao", email=None):
    r = cl.post("/api/auth/verify", json={"phone": phone, "otp": "123456"}).get_json()
    h = {"Authorization": "Bearer " + r["token"]}
    if name:
        cl.put("/api/me", json={"name": name, "email": email}, headers=h)
    return h, r


# ------------------------------------------------------------ profile
def test_new_user_has_no_name_and_cannot_book_until_profile_is_filled(client):
    h, r = login(client, name=None)
    assert r["name"] is None and r["profile_complete"] is False
    start = datetime.fromtimestamp(time.time() + 3600, timezone.utc).isoformat()
    zs = client.get("/api/malls/orion-central/zones", query_string={"start": start, "hours": 1, "vehicle": "bike"}).get_json()["zones"]
    slot = next(c["id"] for z in zs for c in z["slots"] if c["state"] == "free")
    body = {"slot_id": slot, "vehicle": "bike", "start": start, "hours": 1}
    bad = client.post("/api/holds", json=body, headers=h)
    assert bad.status_code == 403 and bad.get_json()["error"] == "profile_incomplete"
    ok = client.put("/api/me", json={"name": "  Asha   Rao ", "email": "Asha@Example.com"}, headers=h)
    assert ok.status_code == 200 and ok.get_json()["name"] == "Asha Rao" and ok.get_json()["email"] == "asha@example.com"
    assert client.post("/api/holds", json=body, headers=h).status_code == 201
    again = client.post("/api/auth/verify", json={"phone": "9000000001", "otp": "123456"}).get_json()
    assert again["name"] == "Asha Rao" and again["profile_complete"]          # name is remembered on the next login


@pytest.mark.parametrize("name,email,code", [("", None, "bad_name"), ("A", None, "bad_name"), ("1234", None, "bad_name"),
                                              ("Asha", "not-an-email", "bad_email")])
def test_profile_validation(client, name, email, code):
    h, _ = login(client, name=None)
    r = client.put("/api/me", json={"name": name, "email": email}, headers=h)
    assert r.status_code == 400 and r.get_json()["error"] == code


def test_markup_in_name_is_stripped(client):
    h, _ = login(client, name=None)
    out = client.put("/api/me", json={"name": "<b>Asha</b>"}, headers=h).get_json()
    assert "<" not in out["name"] and ">" not in out["name"]


# ------------------------------------------------------------ saved vehicles
def test_saved_vehicles_dedupe_limit_and_ownership(client):
    h1, _ = login(client)
    h2, _ = login(client, "9000000002", "Ben")
    r = client.post("/api/me/vehicles", json={"plate": "ka 01 ab 1234", "vehicle_type": "car", "label": "Swift"}, headers=h1)
    assert r.status_code == 201 and r.get_json()["vehicles"][0]["plate"] == "KA 01 AB 1234"
    client.post("/api/me/vehicles", json={"plate": "KA01AB1234", "vehicle_type": "car"}, headers=h1)   # same plate, other spacing
    vs = client.get("/api/me/vehicles", headers=h1).get_json()["vehicles"]
    assert len(vs) == 1 and vs[0]["label"] == "Swift"
    assert client.get("/api/me/vehicles", headers=h2).get_json()["vehicles"] == []                      # private to the owner
    assert client.delete(f"/api/me/vehicles/{vs[0]['id']}", headers=h2).status_code == 404              # can't delete someone else's
    assert client.post("/api/me/vehicles", json={"plate": "xy", "vehicle_type": "car"}, headers=h1).status_code == 400
    for i in range(features.MAX_VEHICLES - 1):
        assert client.post("/api/me/vehicles", json={"plate": f"MH12AB{1000 + i}", "vehicle_type": "car"}, headers=h1).status_code == 201
    assert client.post("/api/me/vehicles", json={"plate": "DL1CAB9999", "vehicle_type": "car"}, headers=h1).status_code == 409
    assert client.delete(f"/api/me/vehicles/{vs[0]['id']}", headers=h1).status_code == 200


def test_paying_with_save_vehicle_remembers_the_plate(client):
    h, _ = login(client)
    start = datetime.fromtimestamp(time.time() + 7200, timezone.utc).isoformat()
    z = client.get("/api/malls/orion-central/zones", query_string={"start": start, "hours": 1, "vehicle": "bike"}).get_json()["zones"]
    slot = next(s["id"] for zz in z for s in zz["slots"] if s["state"] == "free")
    b = client.post("/api/holds", json={"slot_id": slot, "vehicle": "bike", "start": start, "hours": 1}, headers=h).get_json()
    out = client.post(f"/api/bookings/{b['id']}/pay", json={"vehicle_no": "KA05XY7777", "save_vehicle": True}, headers=h).get_json()
    assert out["status"] == "paid" and out["vehicle_saved"]
    v = client.get("/api/me/vehicles", headers=h).get_json()["vehicles"][0]
    assert v["plate"] == "KA05XY7777" and v["vehicle_type"] == "bike"


# ------------------------------------------------------------ waitlist
class Stub:
    """Mall feed whose free count the test controls."""
    def __init__(self, free, total=100): self.free, self.total, self.ok = free, total, True
    def get_availability(self):
        if not self.ok: raise FeedDown("down")
        return {"total": self.total, "free": self.free, "zones": [], "updated_at": time.time()}
    def last_known(self): return {"total": self.total, "free": self.free, "zones": [], "updated_at": time.time() - 90}


def seeded(tmp_path):
    p = str(tmp_path / "w.db"); db.init_db(p); c = db.connect(p)
    for i in (1, 2):
        c.execute("INSERT INTO users(phone,name,created_at) VALUES(?,?,?)", (f"90000000{i:02d}", f"User{i}", time.time()))
    return c, c.execute("SELECT * FROM malls WHERE slug='orion-central'").fetchone()


def test_waitlist_only_when_full_and_alert_fires_once_when_spots_open(tmp_path):
    c, mall = seeded(tmp_path)
    with pytest.raises(service.BookingError) as e:                       # plenty free: no need to wait
        features.join_waitlist(c, 1, mall, Stub(60), "car")
    assert e.value.code == "not_needed"
    ad = Stub(4)                                                          # 4% free = Almost full
    features.join_waitlist(c, 1, mall, ad, "car"); features.join_waitlist(c, 1, mall, ad, "car")   # joining twice is harmless
    features.join_waitlist(c, 2, mall, ad, "car")
    assert len(features.list_waitlist(c, 1)) == 1
    assert features.check_waitlists(c, {"orion-central": ad}) == 0        # still full: nothing sent
    ad.free = 8
    assert features.check_waitlists(c, {"orion-central": ad}) == 0        # 8% is still Almost full
    ad.free = 25
    assert features.check_waitlists(c, {"orion-central": ad}) == 2        # both waiting users alerted
    assert features.check_waitlists(c, {"orion-central": ad}) == 0        # and never twice
    items, unread = features.list_notifications(c, 1)
    assert unread == 1 and "Orion Central" in items[0]["title"] and items[0]["link"] == "#/book/orion-central"
    features.mark_notifications_read(c, 1)
    assert features.list_notifications(c, 1)[1] == 0 and features.list_notifications(c, 2)[1] == 1   # read state is per user
    assert features.list_waitlist(c, 1) == []


def test_no_alert_while_the_feed_is_down_and_cancelled_waits_are_skipped(tmp_path):
    c, mall = seeded(tmp_path)
    ad = Stub(3)
    features.join_waitlist(c, 1, mall, ad, "car"); features.join_waitlist(c, 2, mall, ad, "car")
    features.leave_waitlist(c, 2, mall["id"])
    ad.free, ad.ok = 40, False
    assert features.check_waitlists(c, {"orion-central": ad}) == 0        # numbers are stale: don't claim spots opened
    ad.ok = True
    assert features.check_waitlists(c, {"orion-central": ad}) == 1        # only the user still waiting


def test_waitlist_api(client):
    h, _ = login(client)
    assert client.post("/api/malls/orion-central/waitlist", json={"vehicle": "car"}, headers=h).status_code == 409   # 142/600 free
    r = client.post("/api/malls/garuda-square/waitlist", json={"vehicle": "car"}, headers=h)                         # 14/250 free
    assert r.status_code == 201 and r.get_json()["waitlist"][0]["slug"] == "garuda-square"
    assert client.get("/api/me/notifications", headers=h).get_json() == {"notifications": [], "unread": 0}
    assert client.delete("/api/malls/garuda-square/waitlist", headers=h).get_json()["waitlist"] == []
    assert client.post("/api/malls/nope/waitlist", json={}, headers=h).status_code == 404
    assert client.get("/api/me/notifications").status_code == 401


# ------------------------------------------------------------ busy-time hints
def ist_ts(y, m, d, hh):
    return datetime(y, m, d, hh, 0, tzinfo=features.IST).timestamp()


def test_busy_hints_follow_a_realistic_day():
    wed = lambda h: features.busy_hint("orion-central", ist_ts(2027, 1, 6, h))      # a Wednesday
    assert wed(10)["level"] == "Quiet" and wed(19)["level"] in ("Busy", "Very busy")
    assert wed(19)["pct"] > wed(15)["pct"]
    h = wed(19)
    assert h["better"] and h["better"]["pct"] <= h["pct"] - 15 and "easier" in h["text"]
    assert len(h["hours"]) == len(features.OPEN_HOURS) and h["arrival_hour"] == 19
    sat = features.busy_hint("orion-central", ist_ts(2027, 1, 9, 19))
    assert sat["pct"] >= h["pct"]                                                    # weekends are busier
    small = features.busy_hint("garuda-square", ist_ts(2027, 1, 6, 19))
    big = features.busy_hint("lakeview-mall", ist_ts(2027, 1, 6, 19))
    assert small["pct"] > big["pct"]                                                 # smaller mall fills faster
    assert features.busy_hint("orion-central", ist_ts(2027, 1, 6, 6))["arrival_hour"] is None   # outside opening hours


def test_busy_and_map_data_in_api(client):
    start = datetime.fromtimestamp(ist_ts(2027, 1, 6, 19), timezone.utc).isoformat()
    ms = client.get("/api/malls", query_string={"start": start}).get_json()["malls"]
    assert len(ms) == 3 and all(m["lat"] and m["lng"] and m["directions_url"].startswith("https://www.google.com/maps/dir/") for m in ms)
    assert all(m["busy"]["level"] and m["busy"]["text"] for m in ms)
    b = client.get("/api/malls/orion-central/busy", query_string={"start": start}).get_json()
    assert b["hours"] and b["text"]
    assert client.get("/api/malls/nope/busy").status_code == 404


# ------------------------------------------------------------ upgrading an old database
def test_old_database_is_upgraded_without_losing_data(tmp_path):
    p = str(tmp_path / "old.db")
    o = sqlite3.connect(p)
    o.executescript("""CREATE TABLE users(id INTEGER PRIMARY KEY, phone TEXT UNIQUE NOT NULL, token TEXT, created_at REAL);
        CREATE TABLE malls(id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, area TEXT,
          distance_km REAL, first_hour_rate INTEGER, extra_hour_rate INTEGER);
        INSERT INTO users(phone,token,created_at) VALUES('9111111111','tok',1);
        INSERT INTO malls(slug,name,area,distance_km,first_hour_rate,extra_hour_rate) VALUES('orion-central','Orion Central','Whitefield',2.4,40,30);""")
    o.commit(); o.close()
    db.init_db(p)
    c = db.connect(p)
    assert {"name", "email"} <= db._cols(c, "users") and {"lat", "lng"} <= db._cols(c, "malls")
    assert c.execute("SELECT name FROM users WHERE phone='9111111111'").fetchone()[0] is None      # existing user kept, asked for a name later
    assert c.execute("SELECT lat FROM malls WHERE slug='orion-central'").fetchone()[0] == pytest.approx(12.9698)


# ------------------------------------------------------------ optional licence / address / vehicle at signup
FULL = {"name": "Asha Rao", "email": "asha@example.com", "dl_number": "ka01 2011-0012345", "dl_expiry": "2041-06-30",
        "address_line": "12, 4th Cross, Indiranagar", "address_city": "Bengaluru", "address_pincode": "560038",
        "vehicle": {"plate": "ka 01 ab 7777", "vehicle_type": "car", "model": "Maruti Swift", "colour": "White"}}


def test_signup_with_all_optional_details_saves_them_together(client):
    h, _ = login(client, name=None)
    out = client.put("/api/me", json=FULL, headers=h).get_json()
    assert out["dl_masked"].endswith("2345") and out["dl_masked"].count("\u2022") == len("KA0120110012345") - 4
    assert out["dl_expiry"] == "2041-06-30" and out["address"] == {"line": "12, 4th Cross, Indiranagar", "city": "Bengaluru", "pincode": "560038"}
    v = client.get("/api/me/vehicles", headers=h).get_json()["vehicles"][0]
    assert (v["plate"], v["vehicle_type"], v["model"], v["colour"]) == ("KA 01 AB 7777", "car", "Maruti Swift", "White")


def test_the_full_licence_number_is_never_sent_back(client):
    h, r = login(client, name=None)
    client.put("/api/me", json=FULL, headers=h)
    mine = client.get("/api/me", headers=h).get_json()
    again = client.post("/api/auth/verify", json={"phone": "9000000001", "otp": "123456"}).get_json()   # logging in again issues a new token
    for body in (mine, again):
        assert "KA0120110012345" not in str(body) and "dl_number" not in body and body["dl_masked"].endswith("2345")


def test_everything_optional_really_is_optional(client):
    h, _ = login(client, name=None)
    out = client.put("/api/me", json={"name": "Ben"}, headers=h).get_json()
    assert out["dl_masked"] is None and out["address"] == {"line": None, "city": None, "pincode": None}
    assert client.get("/api/me/vehicles", headers=h).get_json()["vehicles"] == []


def test_leaving_a_field_out_keeps_it_and_empty_clears_it(client):
    h, _ = login(client, name=None)
    client.put("/api/me", json=FULL, headers=h)
    kept = client.put("/api/me", json={"name": "Asha R"}, headers=h).get_json()          # nothing else sent
    assert kept["email"] == "asha@example.com" and kept["dl_masked"].endswith("2345") and kept["address"]["city"] == "Bengaluru"
    cleared = client.put("/api/me", json={"name": "Asha R", "dl_number": "", "address_line": "", "address_city": "", "address_pincode": ""}, headers=h).get_json()
    assert cleared["dl_masked"] is None and cleared["dl_expiry"] is None and cleared["address"]["line"] is None   # expiry goes with the licence


@pytest.mark.parametrize("extra,code", [
    ({"dl_number": "12"}, "bad_dl"), ({"dl_number": "KA01 2011 !!!!!!!"}, "bad_dl"),
    ({"dl_number": "KA0120110012345", "dl_expiry": "30/06/2041"}, "bad_expiry"), ({"dl_expiry": "2041-06-30"}, "bad_expiry"),   # expiry needs a licence
    ({"address_line": "12 Main Rd"}, "bad_address"), ({"address_line": "12 Main Rd", "address_city": "Bengaluru", "address_pincode": "5600"}, "bad_pincode"),
    ({"vehicle": {"plate": "x"}}, "bad_plate"), ({"vehicle": {"plate": "KA01AB7777", "vehicle_type": "truck"}}, "bad_request"),
])
def test_bad_optional_fields_are_rejected_and_nothing_half_saves(client, extra, code):
    h, _ = login(client, name=None)
    r = client.put("/api/me", json={"name": "Asha Rao", **extra}, headers=h)
    assert r.status_code == 400 and r.get_json()["error"] == code
    assert client.get("/api/me", headers=h).get_json()["name"] is None                  # even the valid name was not saved
    assert client.get("/api/me/vehicles", headers=h).get_json()["vehicles"] == []


def test_markup_in_new_text_fields_is_stripped(client):
    h, _ = login(client, name=None)
    out = client.put("/api/me", json={"name": "Asha", "address_line": "<script>x</script> 12 Main Rd", "address_city": "Bengaluru", "address_pincode": "560001",
                                      "vehicle": {"plate": "KA01AB7777", "model": "<b>Swift</b>", "colour": "Red"}}, headers=h).get_json()
    assert "<" not in out["address"]["line"]
    assert "<" not in client.get("/api/me/vehicles", headers=h).get_json()["vehicles"][0]["model"]


def test_database_from_the_previous_version_gains_the_new_columns(tmp_path):
    p = str(tmp_path / "v2.db")
    o = sqlite3.connect(p)
    o.executescript("""CREATE TABLE users(id INTEGER PRIMARY KEY, phone TEXT UNIQUE NOT NULL, token TEXT, created_at REAL, name TEXT, email TEXT);
        CREATE TABLE vehicles(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, plate TEXT NOT NULL, plate_key TEXT NOT NULL,
          vehicle_type TEXT NOT NULL, label TEXT, created_at REAL NOT NULL, UNIQUE(user_id, plate_key));
        INSERT INTO users(phone,name,email) VALUES('9222222222','Old User','o@x.com');
        INSERT INTO vehicles(user_id,plate,plate_key,vehicle_type,created_at) VALUES(1,'KA01AB1111','KA01AB1111','car',1);""")
    o.commit(); o.close()
    db.init_db(p)
    c = db.connect(p)
    assert {"dl_number", "dl_expiry", "addr_line", "addr_city", "addr_pincode"} <= db._cols(c, "users") and {"model", "colour"} <= db._cols(c, "vehicles")
    assert c.execute("SELECT name, email FROM users").fetchone()[:] == ("Old User", "o@x.com")
    assert features.list_vehicles(c, 1)[0]["plate"] == "KA01AB1111"
