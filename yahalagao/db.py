import os, sqlite3
from .adapters import ADAPTERS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, phone TEXT UNIQUE, token TEXT, created_at REAL,
  name TEXT, email TEXT, dl_number TEXT, dl_expiry TEXT, addr_line TEXT, addr_city TEXT, addr_pincode TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS otps(email TEXT PRIMARY KEY, code_hash TEXT NOT NULL, expires_at REAL NOT NULL, tries INTEGER NOT NULL DEFAULT 0,
  last_sent REAL NOT NULL, window_start REAL NOT NULL, sends INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS malls(id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, area TEXT,
  distance_km REAL, first_hour_rate INTEGER, extra_hour_rate INTEGER, lat REAL, lng REAL, city TEXT);
CREATE TABLE IF NOT EXISTS parking_lots(id INTEGER PRIMARY KEY, mall_id INTEGER NOT NULL REFERENCES malls(id), name TEXT);
CREATE TABLE IF NOT EXISTS zones(id INTEGER PRIMARY KEY, lot_id INTEGER NOT NULL REFERENCES parking_lots(id),
  name TEXT NOT NULL, level_order INTEGER, reported_capacity INTEGER);
CREATE TABLE IF NOT EXISTS slots(id INTEGER PRIMARY KEY, zone_id INTEGER NOT NULL REFERENCES zones(id),
  label TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'car', UNIQUE(zone_id, label));
CREATE TABLE IF NOT EXISTS bookings(id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id), slot_id INTEGER NOT NULL REFERENCES slots(id),
  vehicle_type TEXT NOT NULL, vehicle_no TEXT, start_ts REAL NOT NULL, end_ts REAL NOT NULL,
  status TEXT NOT NULL,            -- held | paid | cancelled | expired | released
  hold_expires_at REAL, amount INTEGER NOT NULL, payment_ref TEXT, created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_b_slot ON bookings(slot_id, status, start_ts, end_ts);
CREATE INDEX IF NOT EXISTS ix_b_user ON bookings(user_id);
CREATE TABLE IF NOT EXISTS vehicles(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  plate TEXT NOT NULL, plate_key TEXT NOT NULL, vehicle_type TEXT NOT NULL, label TEXT, model TEXT, colour TEXT, created_at REAL NOT NULL,
  UNIQUE(user_id, plate_key));
CREATE TABLE IF NOT EXISTS waitlist(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  mall_id INTEGER NOT NULL REFERENCES malls(id), vehicle_type TEXT NOT NULL,
  status TEXT NOT NULL,            -- active | notified | cancelled
  created_at REAL NOT NULL, notified_at REAL);
CREATE INDEX IF NOT EXISTS ix_w_active ON waitlist(status, mall_id);
CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, link TEXT, created_at REAL NOT NULL, read_at REAL);
CREATE INDEX IF NOT EXISTS ix_n_user ON notifications(user_id, read_at);
"""

PREFIX = {"Ground": "G", "Basement 1": "B1", "Basement 2": "B2"}
SLOTS_PER_ZONE = 36  # bookable bays per level (the app's reservable pool, a subset of the mall's reported capacity)


def connect(path=None):
    c = sqlite3.connect(path or os.environ.get("YAHALAGAO_DB") or os.path.join(ROOT, "yahalagao.db"),
                        timeout=15, isolation_level=None)  # autocommit; we issue BEGIN/COMMIT ourselves
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    return c


def kind_for(zone_name, i):
    if zone_name == "Ground" and i <= 8:
        return "bike"
    if zone_name == "Basement 1" and i <= 6:
        return "ev"
    return "car"


RENAMED = {"orion-central": ADAPTERS["phoenix-marketcity"], "lakeview-mall": ADAPTERS["vr-bengaluru"], "garuda-square": ADAPTERS["lulu-mall"]}
old_names = {"orion-central": "Orion Central", "lakeview-mall": "Lakeview Mall", "garuda-square": "Garuda Square"}


def _cols(c, table):
    return {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}


def _migrate(c):
    """Upgrade a database created by an older version (adds the new columns, fills in the map pins)."""
    for table, col, ddl in (("users", "name", "TEXT"), ("users", "email", "TEXT"), ("malls", "lat", "REAL"), ("malls", "lng", "REAL"), ("malls", "city", "TEXT"),
                             ("users", "dl_number", "TEXT"), ("users", "dl_expiry", "TEXT"), ("users", "addr_line", "TEXT"),
                             ("users", "addr_city", "TEXT"), ("users", "addr_pincode", "TEXT"),
                             ("vehicles", "model", "TEXT"), ("vehicles", "colour", "TEXT"),
                             ("bookings", "paid_at", "REAL"), ("bookings", "cancelled_at", "REAL"),
                             ("bookings", "refund_amount", "INTEGER"), ("bookings", "refund_ref", "TEXT")):
        if col not in _cols(c, table):
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    # Sign-in is by email now, so a user may have no phone number. Old databases had phone NOT NULL: rebuild the table once.
    if any(r["name"] == "phone" and r["notnull"] for r in c.execute("PRAGMA table_info(users)")):
        cols = ", ".join(sorted(_cols(c, "users") - {"id"}))
        c.execute("PRAGMA foreign_keys=OFF")
        c.execute("BEGIN")
        c.execute("""CREATE TABLE users_new(id INTEGER PRIMARY KEY, phone TEXT UNIQUE, token TEXT, created_at REAL, name TEXT, email TEXT,
                     dl_number TEXT, dl_expiry TEXT, addr_line TEXT, addr_city TEXT, addr_pincode TEXT)""")
        c.execute(f"INSERT INTO users_new(id, {cols}) SELECT id, {cols} FROM users")
        c.execute("DROP TABLE users")
        c.execute("ALTER TABLE users_new RENAME TO users")
        c.execute("COMMIT")
        c.execute("PRAGMA foreign_keys=ON")
    # An email address can belong to one account only (older databases allowed free-text emails: keep the first owner).
    c.execute("UPDATE users SET email=NULL WHERE email IS NOT NULL AND id NOT IN (SELECT MIN(id) FROM users WHERE email IS NOT NULL GROUP BY lower(email))")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_email ON users(lower(email)) WHERE email IS NOT NULL")
    # The first versions used made-up malls. Turn those rows into the real ones in place, so bookings, waitlists and alerts keep working.
    for old, a in RENAMED.items():
        if c.execute("SELECT 1 FROM malls WHERE slug=?", (old,)).fetchone() and not c.execute("SELECT 1 FROM malls WHERE slug=?", (a.slug,)).fetchone():
            c.execute("UPDATE malls SET slug=?, name=?, area=?, city=?, lat=?, lng=? WHERE slug=?", (a.slug, a.name, a.area, a.city, a.lat, a.lng, old))
            c.execute("UPDATE parking_lots SET name=? WHERE mall_id=(SELECT id FROM malls WHERE slug=?)", (f"{a.name} Parking", a.slug))
            if "link" in _cols(c, "notifications"):
                c.execute("UPDATE notifications SET link=REPLACE(link, ?, ?), title=REPLACE(title, ?, ?)", (f"/book/{old}", f"/book/{a.slug}", old_names[old], a.name))
    for a in ADAPTERS.values():
        c.execute("UPDATE malls SET lat=?, lng=? WHERE slug=? AND (lat IS NULL OR lng IS NULL)", (a.lat, a.lng, a.slug))
        c.execute("UPDATE malls SET city=? WHERE slug=? AND city IS NULL", (a.city, a.slug))


def _seed_mall(c, a):
    mid = c.execute("INSERT INTO malls(slug,name,area,distance_km,first_hour_rate,extra_hour_rate,lat,lng,city) VALUES(?,?,?,?,?,?,?,?,?)",
                    (a.slug, a.name, a.area, 0, a.first_hour_rate, a.extra_hour_rate, a.lat, a.lng, a.city)).lastrowid
    lid = c.execute("INSERT INTO parking_lots(mall_id,name) VALUES(?,?)", (mid, f"{a.name} Parking")).lastrowid
    for order, (zname, (total, _)) in enumerate(a.ZONES.items()):
        zid = c.execute("INSERT INTO zones(lot_id,name,level_order,reported_capacity) VALUES(?,?,?,?)", (lid, zname, order, total)).lastrowid
        for i in range(1, SLOTS_PER_ZONE + 1):
            c.execute("INSERT INTO slots(zone_id,label,kind) VALUES(?,?,?)", (zid, f"{PREFIX[zname]}-{i:02d}", kind_for(zname, i)))


def init_db(path=None):
    c = connect(path)
    c.executescript(SCHEMA)
    _migrate(c)
    have = {r[0] for r in c.execute("SELECT slug FROM malls")}
    missing = [a for a in ADAPTERS.values() if a.slug not in have]     # a new database gets all of them, an old one gets only the new ones
    if missing:
        c.execute("BEGIN")
        for a in missing:
            _seed_mall(c, a)
        c.execute("COMMIT")
    c.close()
