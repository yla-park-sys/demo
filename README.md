# Yahalagao (demo)

Live mall parking availability + slot booking. **Demo with fake data, runs locally only.**
Nothing here is deployed to yahalagao.com or any other domain.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py                                            # http://127.0.0.1:8000
```
Use another port with `PORT=9000 python run.py`. The SQLite file `yahalagao.db` is created and seeded on first run
(delete it to reset). Log in with any 10-digit number and OTP **123456**.

## Tests

```bash
python -m pytest -q
```
Covers: 12 users racing for one slot (exactly one wins), overlap rules, unpaid hold expiry freeing the slot,
paying after expiry being refused, same vehicle booked twice for overlapping times being refused (and the API returning 409 for same-slot overlaps), bay/vehicle type match, availability = reported − reservations, mall feed outage.

## How it works

- **Mall adapters** (`yahalagao/adapters/`): one module per mall, all returning the same dict
  (`total`, `free`, per-level `zones`, `updated_at`). Demo adapters are mocks; a background thread random-walks the counts every 10 s.
- **Availability shown** = mall's reported free − active reservations (paid, or held and not expired) overlapping the requested time window.
- **Slot hold**: selecting a slot holds it for 10 min (`HOLD_SECONDS` in `service.py`). A hold only counts while `hold_expires_at` is in the future,
  so expiry is correct instantly; a sweeper thread also marks old holds `expired` every 15 s.
- **One vehicle, one place**: paying is refused (409 `vehicle_busy`) if the same vehicle number already has a paid booking overlapping that time, at any mall or slot. Spaces and case are ignored. A refused booking releases its hold immediately.
- **No double booking**: `create_hold` runs in `BEGIN IMMEDIATE` (SQLite's single writer lock), checks for any overlapping active booking on the slot, then inserts.
- **Live updates**: the pages poll every 5 s. A "feed down" mall shows its last known numbers with a warning. The footer link simulates an outage.
- **Bookable bays**: each level has 36 reservable bays (Ground has 8 bike bays, Basement 1 has 6 EV bays, the rest are car bays).
  Mall-reported totals (e.g. 600) are larger; the mall's occupied count is spread across bays nobody has reserved.
- **Payment**: `yahalagao/payments.py` → `charge()` is marked `RAZORPAY INTEGRATION POINT` with the steps to replace it.
- **Pricing**: first hour + extra hours, ₹15 booking fee, 18% GST on the sum. Bike ×0.5, EV ×1.2.

## API

All JSON. Authenticated routes need `Authorization: Bearer <token>`. Time params: `start` (ISO 8601), `hours` (1–12), `vehicle` (`car|bike|ev`).

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/auth/request-otp` `{phone}` | – | Fake OTP (returns `demo_otp`) |
| POST | `/api/auth/verify` `{phone, otp}` | – | Returns `token` |
| GET | `/api/malls?q&start&hours&vehicle` | – | Mall cards with live availability, status, rate, age |
| GET | `/api/malls/<slug>/zones?start&hours&vehicle` | – | Levels, slot grid (free/taken), price quote |
| POST | `/api/holds` `{slot_id, vehicle, start, hours}` | ✔ | Hold a slot 10 min (409 `slot_taken` if gone) |
| POST | `/api/bookings/<id>/pay` `{vehicle_no}` | ✔ | Fake payment, marks booking paid (410 if hold expired, 409 if the vehicle already has an overlapping booking) |
| POST | `/api/bookings/<id>/release` | ✔ | Give up a hold |
| GET | `/api/bookings/<id>` | ✔ | One booking |
| GET | `/api/me/bookings` | ✔ | Confirmed (paid) bookings only, upcoming and past |
| GET | `/api/qr/<code>.svg` | – | Gate QR (encodes `YAHALAGAO:<code>`) |
| POST | `/api/demo/feed/<slug>/toggle` | – | Demo only: simulate a feed outage |
| GET | `/api/health` | – | Health check |

## Deploy to Render (step by step)

1. Create a GitHub repo and push this folder (`.gitignore` already excludes `.venv` and the database).
2. On render.com: **New → Blueprint** (or **New → Web Service**) and pick the repo. The `render.yaml` sets the build/start commands,
   Python version, health check and `DEMO_MODE=0` (hides the demo-only feed-outage switch on the public site).
3. Wait for the deploy, then open the `onrender.com` address and try a booking.
4. **Custom domain**: service → Settings → Custom Domains → add your domain. Render shows the DNS records to create.
   In GoDaddy → DNS, add those records (usually a CNAME for `www` and an A record for the bare domain) and delete GoDaddy's default parked A record.
   HTTPS is issued automatically once DNS resolves (minutes to a few hours).
5. Check Render's current plan page: free instances may sleep when idle, and their files may reset on restart or redeploy,
   which wipes the SQLite bookings (the app re-seeds itself). For lasting data use a persistent disk or PostgreSQL.

Public-site warning: login still accepts the fixed OTP **123456** for any phone number and payments are fake, so keep it clearly a demo
(or password-protect it) until real SMS OTP, Razorpay and real mall feeds are added.

## Deploying later (when you're ready)

1. **Host**: any Python host (Render, Railway, Fly.io, a VPS). Run with
   `gunicorn -w 1 -k gthread --threads 8 'yahalagao.server:create_app()'` and put it behind HTTPS.
   Use one worker while on SQLite and the in-process mock simulator.
2. **Database**: switch to PostgreSQL before real traffic. Replace the overlap check with a database constraint:
   `EXCLUDE USING gist (slot_id WITH =, tstzrange(start_ts, end_ts) WITH &&) WHERE (status = 'paid')`
   (needs `btree_gist`), and treat holds as short-lived rows or use `SELECT ... FOR UPDATE` on the slot row.
3. **Real data**: replace each mock adapter's `tick`/`get_availability` with calls to the mall's parking system.
4. **Auth**: add an SMS OTP provider in `request_otp` and remove `demo_otp`; expire tokens; rate-limit.
5. **Payments**: implement Razorpay as described in `payments.py`, including signature verification and webhook.
6. **Domain**: only then point yahalagao.com (DNS) at the host and enable HTTPS.
