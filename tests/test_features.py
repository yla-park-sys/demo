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


def otp_login(cl, email):
    assert cl.post("/api/auth/request-otp", json={"email": email}).status_code == 200
    return cl.post("/api/auth/verify", json={"email": email, "otp": "123456"}).get_json()


def login(cl, phone="9000000001", name="Asha Rao", email=None):
    r = otp_login(cl, f"u{phone}@example.com")
    h = {"Authorization": "Bearer " + r["token"]}
    if name:
        cl.put("/api/me", json={"name": name, "email": email}, headers=h)
    return h, r


# ------------------------------------------------------------ profile
def test_new_user_has_no_name_and_cannot_book_until_profile_is_filled(client):
    h, r = login(client, name=None)
    assert r["name"] is None and r["profile_complete"] is False
    start = datetime.fromtimestamp(time.time() + 3600, timezone.utc).isoformat()
    zs = client.get("/api/malls/phoenix-marketcity/zones", query_string={"start": start, "hours": 1, "vehicle": "bike"}).get_json()["zones"]
    slot = next(c["id"] for z in zs for c in z["slots"] if c["state"] == "free")
    body = {"slot_id": slot, "vehicle": "bike", "start": start, "hours": 1}
    bad = client.post("/api/holds", json=body, headers=h)
    assert bad.status_code == 403 and bad.get_json()["error"] == "profile_incomplete"
    ok = client.put("/api/me", json={"name": "  Asha   Rao ", "email": "Asha@Example.com"}, headers=h)
    assert ok.status_code == 200 and ok.get_json()["name"] == "Asha Rao"
    assert ok.get_json()["email"] == "u9000000001@example.com"            # the login email is the account email; the profile form can't change it
    assert client.post("/api/holds", json=body, headers=h).status_code == 201
    again = otp_login(client, "u9000000001@example.com")
    assert again["name"] == "Asha Rao" and again["profile_complete"]          # name is remembered on the next login


@pytest.mark.parametrize("name,email,code", [("", None, "bad_name"), ("A", None, "bad_name"), ("1234", None, "bad_name")])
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
    z = client.get("/api/malls/phoenix-marketcity/zones", query_string={"start": start, "hours": 1, "vehicle": "bike"}).get_json()["zones"]
    slot = next(s["id"] for zz in z for s in zz["slots"] if s["state"] == "free")
    b = client.post("/api/holds", json={"slot_id": slot, "vehicle": "bike", "start": start, "hours": 1}, headers=h).get_json()
    out = client.post(f"/api/bookings/{b['id']}/pay", json={"vehicle_no": "KA05XY7777", "save_vehicle": True}, headers=h).get_json()
    assert out["status"] == "paid" and out["vehicle_saved"]
    v = client.get("/api/me/vehicles", headers=h).get_json()["vehicles"][0]
    assert v["plate"] == "KA 05 XY 7777" and v["vehicle_type"] == "bike"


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
    return c, c.execute("SELECT * FROM malls WHERE slug='phoenix-marketcity'").fetchone()


def test_waitlist_only_when_full_and_alert_fires_once_when_spots_open(tmp_path):
    c, mall = seeded(tmp_path)
    with pytest.raises(service.BookingError) as e:                       # plenty free: no need to wait
        features.join_waitlist(c, 1, mall, Stub(60), "car")
    assert e.value.code == "not_needed"
    ad = Stub(4)                                                          # 4% free = Almost full
    features.join_waitlist(c, 1, mall, ad, "car"); features.join_waitlist(c, 1, mall, ad, "car")   # joining twice is harmless
    features.join_waitlist(c, 2, mall, ad, "car")
    assert len(features.list_waitlist(c, 1)) == 1
    assert features.check_waitlists(c, {"phoenix-marketcity": ad}) == 0        # still full: nothing sent
    ad.free = 8
    assert features.check_waitlists(c, {"phoenix-marketcity": ad}) == 0        # 8% is still Almost full
    ad.free = 25
    assert features.check_waitlists(c, {"phoenix-marketcity": ad}) == 2        # both waiting users alerted
    assert features.check_waitlists(c, {"phoenix-marketcity": ad}) == 0        # and never twice
    items, unread = features.list_notifications(c, 1)
    assert unread == 1 and "Phoenix Marketcity" in items[0]["title"] and items[0]["link"] == "#/book/phoenix-marketcity"
    features.mark_notifications_read(c, 1)
    assert features.list_notifications(c, 1)[1] == 0 and features.list_notifications(c, 2)[1] == 1   # read state is per user
    assert features.list_waitlist(c, 1) == []


def test_no_alert_while_the_feed_is_down_and_cancelled_waits_are_skipped(tmp_path):
    c, mall = seeded(tmp_path)
    ad = Stub(3)
    features.join_waitlist(c, 1, mall, ad, "car"); features.join_waitlist(c, 2, mall, ad, "car")
    features.leave_waitlist(c, 2, mall["id"])
    ad.free, ad.ok = 40, False
    assert features.check_waitlists(c, {"phoenix-marketcity": ad}) == 0        # numbers are stale: don't claim spots opened
    ad.ok = True
    assert features.check_waitlists(c, {"phoenix-marketcity": ad}) == 1        # only the user still waiting


def test_waitlist_api(client):
    h, _ = login(client)
    assert client.post("/api/malls/phoenix-marketcity/waitlist", json={"vehicle": "car"}, headers=h).status_code == 409   # 142/600 free
    r = client.post("/api/malls/lulu-mall/waitlist", json={"vehicle": "car"}, headers=h)                         # 14/250 free
    assert r.status_code == 201 and r.get_json()["waitlist"][0]["slug"] == "lulu-mall"
    assert client.get("/api/me/notifications", headers=h).get_json() == {"notifications": [], "unread": 0}
    assert client.delete("/api/malls/lulu-mall/waitlist", headers=h).get_json()["waitlist"] == []
    assert client.post("/api/malls/nope/waitlist", json={}, headers=h).status_code == 404
    assert client.get("/api/me/notifications").status_code == 401


# ------------------------------------------------------------ busy-time hints
def ist_ts(y, m, d, hh):
    return datetime(y, m, d, hh, 0, tzinfo=features.IST).timestamp()


def test_busy_hints_follow_a_realistic_day():
    wed = lambda h: features.busy_hint("phoenix-marketcity", ist_ts(2027, 1, 6, h))      # a Wednesday
    assert wed(10)["level"] == "Quiet" and wed(19)["level"] in ("Busy", "Very busy")
    assert wed(19)["pct"] > wed(15)["pct"]
    h = wed(19)
    assert h["better"] and h["better"]["pct"] <= h["pct"] - 15 and "easier" in h["text"]
    assert len(h["hours"]) == len(features.OPEN_HOURS) and h["arrival_hour"] == 19
    sat = features.busy_hint("phoenix-marketcity", ist_ts(2027, 1, 9, 19))
    assert sat["pct"] >= h["pct"]                                                    # weekends are busier
    small = features.busy_hint("lulu-mall", ist_ts(2027, 1, 6, 19))
    big = features.busy_hint("vr-bengaluru", ist_ts(2027, 1, 6, 19))
    assert small["pct"] > big["pct"]                                                 # smaller mall fills faster
    assert features.busy_hint("phoenix-marketcity", ist_ts(2027, 1, 6, 6))["arrival_hour"] is None   # outside opening hours


def test_busy_and_map_data_in_api(client):
    d = datetime.fromtimestamp(time.time() + 2 * 86400, timezone.utc)                 # two days from now: inside the 5-day booking window
    start = datetime.fromtimestamp(ist_ts(d.year, d.month, d.day, 19), timezone.utc).isoformat()
    ms = client.get("/api/malls", query_string={"start": start}).get_json()["malls"]
    assert len(ms) == 21 and all(m["lat"] and m["lng"] and m["directions_url"].startswith("https://www.google.com/maps/dir/") for m in ms)
    assert all(m["busy"]["level"] and m["busy"]["text"] for m in ms)
    b = client.get("/api/malls/phoenix-marketcity/busy", query_string={"start": start}).get_json()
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
    # the made-up mall from the first versions becomes the real one, in place (same row, so old bookings keep pointing at it)
    r = c.execute("SELECT id, name, area, city, lat, lng FROM malls").fetchall()
    assert [x["name"] for x in r if x["id"] == 1] == ["Phoenix Marketcity"] and r[0]["city"] == "Bengaluru"
    assert r[0]["lat"] == pytest.approx(12.9969543) and r[0]["lng"] == pytest.approx(77.6965542)
    assert c.execute("SELECT COUNT(*) FROM malls WHERE slug='orion-central'").fetchone()[0] == 0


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
    again = otp_login(client, "u9000000001@example.com")   # logging in again issues a new token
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
    assert kept["email"] == "u9000000001@example.com" and kept["dl_masked"].endswith("2345") and kept["address"]["city"] == "Bengaluru"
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


# ------------------------------------------------------------ the 21 malls in 7 cities
CITY_BOX = {  # (lat min, lat max, lng min, lng max): a mall's pin must fall inside its own city, a cheap guard against typos
    "Bengaluru": (12.8, 13.2, 77.4, 77.8), "Mumbai": (18.85, 19.30, 72.75, 73.05), "Delhi": (28.40, 28.90, 76.85, 77.40),
    "Noida": (28.45, 28.65, 77.30, 77.45), "Kolkata": (22.45, 22.70, 88.25, 88.50), "Hyderabad": (17.2, 17.6, 78.2, 78.65),
    "Dhanbad": (23.7, 23.9, 86.3, 86.55)}


def test_catalogue_has_three_malls_in_each_of_seven_cities_with_pins_inside_their_city():
    from yahalagao.catalogue import CATALOGUE
    from yahalagao.adapters import ADAPTERS
    assert len(CATALOGUE) == 21 == len(ADAPTERS) == len({m["slug"] for m in CATALOGUE})
    by_city = {}
    for m in CATALOGUE:
        by_city.setdefault(m["city"], []).append(m)
        lat0, lat1, lng0, lng1 = CITY_BOX[m["city"]]
        assert lat0 < m["lat"] < lat1 and lng0 < m["lng"] < lng1, m["name"]
        assert all(0 < free <= total for total, free in m["zones"].values()), m["name"]
    assert {c: len(v) for c, v in by_city.items()} == {c: 3 for c in CITY_BOX}
    assert len({(m["lat"], m["lng"]) for m in CATALOGUE}) == 21               # no two malls share a pin


def test_directory_lists_every_mall_and_city_in_order(client):
    d = client.get("/api/directory").get_json()
    assert len(d["malls"]) == 21 and d["cities"] == ["Bengaluru", "Mumbai", "Delhi", "Noida", "Kolkata", "Hyderabad", "Dhanbad"]
    assert {"slug", "name", "area", "city", "lat", "lng"} == set(d["malls"][0]) and "free" not in d["malls"][0]


def test_search_matches_name_area_or_city_and_all_words_must_match(client):
    names = lambda q: sorted(m["name"] for m in client.get("/api/malls", query_string={"q": q}).get_json()["malls"])
    assert len(names("mumbai")) == 3 and len(names("DHANBAD")) == 3
    assert names("saket") == ["Select Citywalk"]
    assert names("phoenix mumbai") == ["Phoenix Marketcity"] and names("phoenix") == ["Phoenix Marketcity"] * 2
    assert names("nowhere") == []


def test_app_can_ask_for_only_the_malls_it_is_showing(client):
    ms = client.get("/api/malls", query_string={"slugs": "quest-mall,lulu-mall"}).get_json()["malls"]
    assert sorted(m["slug"] for m in ms) == ["lulu-mall", "quest-mall"]
    assert all(m["city"] and m["free"] >= 0 and m["total"] > 0 for m in ms)


def test_simulated_numbers_are_varied_and_sane(client):
    ms = client.get("/api/malls").get_json()["malls"]
    assert len({m["status_key"] for m in ms}) >= 2                            # not every mall looks the same
    assert all(0 <= m["free"] <= m["total"] for m in ms)


def test_existing_database_gains_the_new_malls_and_keeps_its_old_ones(tmp_path):
    p = str(tmp_path / "three.db")
    db.init_db(p)
    c = db.connect(p)
    for slug in [r[0] for r in c.execute("SELECT slug FROM malls WHERE id>3")]:          # pretend this is the previous version: only 3 malls
        mid = c.execute("SELECT id FROM malls WHERE slug=?", (slug,)).fetchone()[0]
        lot = c.execute("SELECT id FROM parking_lots WHERE mall_id=?", (mid,)).fetchone()[0]
        zs = [z[0] for z in c.execute("SELECT id FROM zones WHERE lot_id=?", (lot,))]
        for z in zs:
            c.execute("DELETE FROM slots WHERE zone_id=?", (z,))
        c.execute("DELETE FROM zones WHERE lot_id=?", (lot,)); c.execute("DELETE FROM parking_lots WHERE id=?", (lot,)); c.execute("DELETE FROM malls WHERE id=?", (mid,))
    assert c.execute("SELECT COUNT(*) FROM malls").fetchone()[0] == 3
    slot_before = c.execute("SELECT COUNT(*) FROM slots").fetchone()[0]
    c.close()
    db.init_db(p); db.init_db(p)                                                          # second start must add nothing more
    c = db.connect(p)
    assert c.execute("SELECT COUNT(*) FROM malls").fetchone()[0] == 21
    assert c.execute("SELECT COUNT(*) FROM slots").fetchone()[0] == 21 * 3 * 36 > slot_before
    assert [r[0] for r in c.execute("SELECT slug FROM malls WHERE id<=3")] == ["phoenix-marketcity", "vr-bengaluru", "lulu-mall"]


# ------------------------------------------------------------ featured metros and never-stale pages
def test_directory_names_the_metro_cities_for_the_featured_malls(client):
    d = client.get("/api/directory").get_json()
    assert d["metros"] == ["Bengaluru", "Mumbai", "Delhi", "Kolkata", "Hyderabad"]          # Noida and Dhanbad are not metros
    assert set(d["metros"]) <= set(d["cities"])


def test_pages_are_never_served_from_a_stale_browser_copy(client):
    home = client.get("/")
    assert home.headers["Cache-Control"] == "no-cache"
    html = home.get_data(as_text=True)
    import re
    assert re.search(r'/app\.js\?v=\d+', html) and re.search(r'/style\.css\?v=\d+', html)   # versioned links: a deploy shows up at once
    assert client.get("/app.js").headers["Cache-Control"] == "no-cache"
    assert client.get("/api/malls").headers["Cache-Control"] == "no-store"
    assert "max-age" in client.get("/vendor/leaflet/leaflet.js").headers["Cache-Control"]


# ------------------------------------------------------------ city totals for the home-page line
def test_city_summary_adds_up_every_mall_in_the_city(client):
    c = client.get("/api/cities/Mumbai/summary").get_json()
    ms = client.get("/api/malls", query_string={"q": "mumbai"}).get_json()["malls"]
    assert c["city"] == "Mumbai" and c["malls"] == 3 == len(ms)
    assert c["free"] == sum(m["free"] for m in ms) and c["total"] == sum(m["total"] for m in ms) and c["feeds_down"] == 0
    one = client.get("/api/malls", query_string={"slugs": ms[0]["slug"]}).get_json()["malls"][0]["free"]
    assert c["free"] > one                                              # the city number is not just one mall's


def test_city_summary_ignores_case_and_rejects_unknown_cities(client):
    assert client.get("/api/cities/dELHI/summary").get_json()["city"] == "Delhi"
    assert client.get("/api/cities/Pune/summary").status_code == 404


def test_city_summary_counts_malls_whose_feed_is_down(client):
    from yahalagao.adapters import ADAPTERS
    ADAPTERS["quest-mall"].down = True
    try:
        c = client.get("/api/cities/Kolkata/summary").get_json()
    finally:
        ADAPTERS["quest-mall"].down = False
    assert c["feeds_down"] == 1 and c["malls"] == 3


def test_city_total_leaves_out_malls_whose_feed_is_down(client):
    from yahalagao.adapters import ADAPTERS
    ms = {m["slug"]: m["free"] for m in client.get("/api/malls", query_string={"q": "kolkata"}).get_json()["malls"]}
    ADAPTERS["quest-mall"].down = True
    try:
        c = client.get("/api/cities/Kolkata/summary").get_json()
    finally:
        ADAPTERS["quest-mall"].down = False
    assert c["malls"] == 3 and c["live_malls"] == 2 and c["feeds_down"] == 1
    assert c["free"] == sum(v for k, v in ms.items() if k != "quest-mall")        # Quest Mall's last count is not included


def test_city_total_when_every_mall_in_it_is_down(client):
    from yahalagao.adapters import ADAPTERS
    slugs = ("select-citywalk", "dlf-promenade", "pacific-mall-tagore-garden")
    for s in slugs:
        ADAPTERS[s].down = True
    try:
        c = client.get("/api/cities/Delhi/summary").get_json()
    finally:
        for s in slugs:
            ADAPTERS[s].down = False
    assert c["live_malls"] == 0 and c["free"] == 0 and c["feeds_down"] == 3


def test_footer_notice_is_a_server_setting(tmp_path, monkeypatch):
    from yahalagao.server import create_app
    def cfg():
        return create_app(str(tmp_path / "n.db"), simulate=False).test_client().get("/api/config").get_json()
    monkeypatch.delenv("DEMO_NOTICE", raising=False)
    assert cfg()["notice"] == "Preview with simulated parking data"
    monkeypatch.setenv("DEMO_NOTICE", "Pilot with Phoenix Marketcity")
    assert cfg()["notice"] == "Pilot with Phoenix Marketcity"
    monkeypatch.setenv("DEMO_NOTICE", "   ")
    assert cfg()["notice"] == ""


def test_indian_plate_formats():
    from yahalagao import plates
    good = {"ka01ab1234": "KA 01 AB 1234", "KA-01-AB-1234": "KA 01 AB 1234", "DL1CAB9999": "DL 01 CAB 9999",
            "MH 12 A 0001": "MH 12 A 0001", "22BH1234AA": "22 BH 1234 AA", "23 bh 0001 z": "23 BH 0001 Z",
            "TS09EA1234": "TS 09 EA 1234"}
    for raw, shown in good.items():
        assert plates.parse(raw)[1] == shown, raw
    for raw in ["", "xy", "KA01AB123", "KA01AB12345", "ZZ01AB1234", "KA00AB1234", "KA01AB0000", "KA01 1234",
                "KA011AB1234", "22BH1234IA", "22BH1234OO", "22BH0000AA", "22BH1234ABC", "BH22AA1234", "1234567890"]:
        assert plates.parse(raw) is None, raw


def test_bad_plate_is_refused_when_paying_and_saving(client):
    h, _ = login(client, "9000000931")
    start = datetime.fromtimestamp(time.time() + 7200, timezone.utc).isoformat()
    z = client.get("/api/malls/phoenix-marketcity/zones", query_string={"start": start, "hours": 1, "vehicle": "car"}).get_json()["zones"]
    slot = next(s["id"] for zz in z for s in zz["slots"] if s["state"] == "free")
    b = client.post("/api/holds", json={"slot_id": slot, "vehicle": "car", "start": start, "hours": 1}, headers=h).get_json()
    r = client.post(f"/api/bookings/{b['id']}/pay", json={"vehicle_no": "ABCD1234"}, headers=h)
    assert r.status_code == 400 and r.get_json()["error"] == "bad_plate"
    assert client.post("/api/me/vehicles", json={"plate": "ZZ99ZZ9999", "vehicle_type": "car"}, headers=h).status_code == 400
    ok = client.post(f"/api/bookings/{b['id']}/pay", json={"vehicle_no": "22 bh 1234 aa"}, headers=h).get_json()
    assert ok["status"] == "paid" and ok["vehicle_no"] == "22 BH 1234 AA"


def test_bookings_only_up_to_five_days_ahead(client):
    from datetime import datetime, timezone
    h, _ = login(client, "9000000941")
    assert client.put("/api/me", json={"name": "Asha Rao"}, headers=h).status_code == 200
    def iso(days): return datetime.fromtimestamp(time.time() + days * 86400, timezone.utc).isoformat()
    ok_start = iso(4.9)
    z = client.get("/api/malls/phoenix-marketcity/zones", query_string={"start": ok_start, "hours": 1, "vehicle": "car"})
    assert z.status_code == 200
    slot = next(s["id"] for zz in z.get_json()["zones"] for s in zz["slots"] if s["state"] == "free")
    assert client.post("/api/holds", json={"slot_id": slot, "vehicle": "car", "start": ok_start, "hours": 1}, headers=h).status_code == 201
    far = client.post("/api/holds", json={"slot_id": slot, "vehicle": "car", "start": iso(5.2), "hours": 1}, headers=h)
    assert far.status_code == 400 and far.get_json()["error"] == "too_far"
    twenty_years = client.post("/api/holds", json={"slot_id": slot, "vehicle": "car", "start": iso(365 * 20), "hours": 1}, headers=h)
    assert twenty_years.status_code == 400 and twenty_years.get_json()["error"] == "too_far"
    for url in ("/api/malls/phoenix-marketcity/zones", "/api/malls", "/api/cities/Bengaluru/summary"):
        r = client.get(url, query_string={"start": iso(30), "hours": 1, "vehicle": "car"})
        assert r.status_code == 400 and r.get_json()["error"] == "too_far", url
