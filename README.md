# Yahalagao (demo)

Live mall parking availability + slot booking. **A preview with simulated parking data.**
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
Covers (in `tests/`): 12 users racing for one slot (exactly one wins), overlap rules, unpaid hold expiry freeing the slot,
paying after expiry being refused, same vehicle booked twice for overlapping times being refused (and the API returning 409 for same-slot overlaps), bay/vehicle type match, availability = reported − reservations, mall feed outage.

## Features added in v2

- **Your details**: a new user is asked for their name (and optional email) right after the OTP. The header then shows their name (tap it for the account sheet) instead of the phone number. Booking needs a name (`403 profile_incomplete` otherwise).
- **Saved vehicles**: tick "Save this vehicle" when paying, or manage them in the account sheet. They appear as one-tap chips on the booking page (a single saved vehicle of the searched type is pre-filled).
- **Waitlist alerts**: on an "Almost full" mall tap "Notify me when more spots open". When the mall is no longer "Almost full" (10% or more free) the waiting user gets an alert once, shown under the bell icon. **Alerts are in-app only in the demo.** Where to plug SMS / WhatsApp / push: the marked line in `check_waitlists()` in `yahalagao/features.py`.
- **Map and directions**: a List / Map switch on the home page (Leaflet, bundled in `static/vendor/leaflet`, tiles from OpenStreetMap), "Near me" for distances from your location, and a Directions button that opens Google Maps. The three demo malls are pinned at approximate area centres: put each real entrance in `lat`/`lng` on its adapter. OpenStreetMap's public tile server is fine for a demo but not for heavy traffic: switch to a paid tile provider before launch.
- **Busy-time hints**: a hint on each card for your arrival time and a "Busy times" chart on the booking page. **These come from a formula in the demo** (lunch and evening peaks, busier weekends, small malls fill faster). To use real data, record availability samples and replace `typical_occupancy()` in `yahalagao/features.py` with an average by weekday and hour.
- Existing databases are upgraded automatically on start (new columns and tables are added, nothing is deleted).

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
| POST | `/api/auth/verify` `{phone, otp}` | – | Returns `token` plus the profile (`name` is empty for a new user, so the app asks for it) |
| GET | `/api/malls?q&start&hours&vehicle` | – | Mall cards: availability, status, rate, age, `lat`/`lng`, `directions_url`, `busy` hint |
| GET | `/api/malls/<slug>/zones?start&hours&vehicle` | – | Levels, slot grid (free/taken), price quote |
| POST | `/api/holds` `{slot_id, vehicle, start, hours}` | ✔ | Hold a slot 10 min (409 `slot_taken` if gone) |
| POST | `/api/bookings/<id>/pay` `{vehicle_no}` | ✔ | Fake payment, marks booking paid (410 if hold expired, 409 if the vehicle already has an overlapping booking) |
| POST | `/api/bookings/<id>/release` | ✔ | Give up a hold |
| GET | `/api/bookings/<id>` | ✔ | One booking |
| GET | `/api/me/bookings` | ✔ | Confirmed (paid) bookings only, upcoming and past |
| GET | `/api/me` | ✔ | Your profile (`name`, `email`, `phone`, `profile_complete`) |
| PUT | `/api/me` `{name, email?}` | ✔ | Save your name (required to book) and optional email |
| GET | `/api/me/vehicles` | ✔ | Saved vehicles |
| POST | `/api/me/vehicles` `{plate, vehicle_type, label?}` | ✔ | Save a vehicle (same plate twice just updates it; max 10) |
| DELETE | `/api/me/vehicles/<id>` | ✔ | Remove a saved vehicle |
| POST | `/api/malls/<slug>/waitlist` `{vehicle}` | ✔ | Join the waitlist (only when the mall is "Almost full") |
| DELETE | `/api/malls/<slug>/waitlist` | ✔ | Stop waiting |
| GET | `/api/me/waitlist` | ✔ | Malls you are waiting on |
| GET | `/api/me/notifications` | ✔ | Your alerts and the unread count (also runs the waitlist check) |
| POST | `/api/me/notifications/read` | ✔ | Mark all alerts read |
| GET | `/api/malls/<slug>/busy?start` | – | Busy-time hint and hourly pattern for that day |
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


## Optional details at sign-up (v2.1)

After the OTP, a new user is asked for a name (required) and an email (optional). Three collapsed sections let them add, right away
or later from the account sheet: **driving licence** (number + expiry), **vehicle** (registration, type, make/model, colour) and
**home address** (line, city, 6-digit PIN). Nothing in them is required.

* `PUT /api/me` takes `name`, `email`, `dl_number`, `dl_expiry`, `address_line`, `address_city`, `address_pincode` and an optional
  `vehicle {plate, vehicle_type, model, colour}`. A field that is left out stays as it was; an empty value clears it.
  Everything is validated before anything is written, so a bad field never half-saves.
* The full licence number is **never sent back** to the browser (only `dl_masked`, the last 4 characters) and is not kept in `localStorage`.
* **Before a real launch:** the licence number and address are stored as plain text in SQLite. Encrypt them at rest (or do not collect
  them until a feature needs them), add a privacy notice, and think about India's DPDP Act consent rules.

## The malls (v2.3): 21 real malls in 7 cities

Bengaluru, Mumbai, Delhi, Noida, Kolkata, Hyderabad and Dhanbad, three malls each (list: `yahalagao/catalogue.py`).
Names, areas and map pins (the building centre, from Google Maps) are real. **The free-bay counts, prices and busy-time hints are simulated.**

**Which malls the home page shows** (never more than a few cards, however many malls exist)
1. **What was typed in the search box** (mall, area or city name, e.g. "Saket", "quest"), or the City dropdown (both can be combined, e.g. City = Kolkata + "quest"). This always wins, because someone
   may be booking for a mall in another city. The city in the page heading comes from here. Results are drawn 6 at a time with a "Show more" button.
2. **Otherwise the visitor's live location** (only after they press *Near me* and allow it): the 3 nearest malls in their city, with a
   "See all N malls in {city}" button. Needs a mall within 60 km, otherwise the page says so and shows the featured malls.
3. **Otherwise 3 featured malls**: random, each from a different metro city (`METROS` in `catalogue.py`), highlighted with a "Featured" label,
   picked once per visit. This block is the place to grow into a dashboard later (cities covered, bookings made...).

The heading says "Featured malls" until the visitor searches or shares their location. Distances appear only from a real
location and only when within 100 km. "km away" is never a fixed number.

**Pages are never stale:** `index.html` links `app.js` and `style.css` with a version, and the server tells browsers to re-check them on every visit,
so a new deploy shows up at once instead of an old saved script talking to the new server.

**The line under the heading:** before we know where the visitor is looking it says how much we cover ("7 cities · 21 malls covered"). Once the visitor
searches or picks a city, or shares their location and a mall is within 60 km, it says "N spots free right now in {city}", the total over every mall in
that city **whose live feed is up** (a mall that is down is left out, because its old count is not "free right now"). If nothing is
left to count it says "All slots booked for {city}". It never shows a figure for the whole country.

**Endpoints:** `GET /api/cities/<city>/summary` (free spots over all malls in a city), `GET /api/directory` (every mall without availability, plus the city and metro lists), `GET /api/malls?slugs=a,b,c` (availability for only
the malls on screen), and `GET /api/malls?q=...` (every word must appear in the name, area or city).

**Adding a mall:** add one row to `_ROWS` in `catalogue.py` (slug, name, area, city, lat, lng, size L/M/S). An existing database gets the new mall on the next start.
**Changing a city's prices:** `CITY_RATES` in the same file.


## The notice at the bottom of the page

It says "Preview with simulated parking data". Change the words with the `DEMO_NOTICE` environment variable (on Render: Environment tab), or set it to an
empty value to hide it, for example once real mall feeds are connected. No code change or redeploy of code is needed, only a restart.
The "Simulate feed outage" link is a separate switch: it shows only when `DEMO_MODE=1`.
(The sign-in step still says the OTP is fake and the payment step says no money is charged: those stay until real SMS and Razorpay are connected.)

## Vehicle number check (v2.4)
Every place a vehicle number is entered (booking, saved vehicles, sign-up) accepts only Indian formats:
standard RTO series (`KA 01 AB 1234`, state code + 1-2 digit RTO + 1-3 letters + 4 digits) and Bharat series
(`22 BH 1234 AA`, no letters I or O). Case, spaces and dashes are ignored, and numbers are stored spaced the usual way.
The rule lives in `yahalagao/plates.py` (server) and is mirrored in `static/app.js` (instant message). It checks the
*shape* only; confirming a number is really registered would need the government Vahan service. Army, diplomatic and
temporary-registration plates are not accepted yet.

## Email login codes (v3.0)
Sign-in is by **email + 6-digit code** (the phone number is no longer asked). The code is sent through Brevo's transactional email API.

| Setting (env) | Meaning |
|---|---|
| `BREVO_API_KEY` | Brevo API key (Restricted, "Transactional email: All"). Secret: set it in Render, never in code. |
| `OTP_MODE` | `email` = real emails. `demo` = no email, code is always `123456` (local work and tests only). If unset: `email` when a key exists, otherwise `demo`. Set `email` on the public site so it can never fall back to the demo code. |
| `OTP_FROM_EMAIL` | Sender, default `no-reply@yahalagao.com` (the domain must be authenticated in Brevo). |
| `OTP_REPLY_TO` | Where replies go, default `support@yahalagao.com`. |
| `OTP_SECRET` | Optional. Key used to hash codes. If unset, one is generated and kept in the database. |

Safety rules (see `yahalagao/otp.py`): codes expire after 5 minutes; only an HMAC hash of the code is stored; 5 wrong tries throw the code away;
one code per address per 30 s, 5 per address per hour, 20 requests per IP per hour; a new code replaces the old one; if Brevo fails, nothing is stored and
the user sees a plain "couldn't send" message. An email address is one account, and the profile form cannot change it.
Older databases are upgraded in place (the users table no longer requires a phone number). Brevo API keys expire after 1 year or 90 days unused: if codes stop
arriving, check the key first.

## Map view (v3.1)
The List/Map switch only appears when one city is in view (a city picked, a city typed, or the city found from "Near me"). With "All cities" there is just the list.
On the map every mall is a dot at its real position with its **name** on a label above it (dot colour = how full it is); labels that would overlap are lifted apart.
After "Near me" a blue dot marks the visitor's live location and each label shows the straight-line distance (only under 100 km). Tap a label for free spots, distance and Book / Directions.

## Location (v3.2)
There is no "Near me" button any more. When the home page opens the browser's own Allow / Block popup asks for the visitor's location, once per visit.
Allowed: the nearest city's malls are shown and every card/label shows its distance. Blocked or unsupported: the featured malls and the City / search boxes work as before,
and a short note explains how to switch location on. Location is only used in the browser to sort and measure; it is never sent to the server or stored.

## Booking confirmation email (v3.3)
When a booking is paid, the account's email address gets a confirmation (booking ID, mall, level and slot, vehicle, times in IST, duration, amount, a button to open the
booking and its QR code, and a directions link). Sent through Brevo from `no-reply@yahalagao.com`, replies go to `support@yahalagao.com` (`OTP_FROM_EMAIL`, `OTP_REPLY_TO`).
* Sent once per booking (paying again does nothing), in the background: a slow or failed email never delays or undoes a booking (failures are only logged).
* Only when email is really set up (`BREVO_API_KEY` set and `OTP_MODE` not `demo`), so local runs and tests send nothing.
* While payments are still the fake ones the email says "This is a preview booking, so no real payment was taken". That line disappears by itself once real payment
  references (not starting with `FAKE-`) are stored, i.e. after Razorpay is plugged in.
* `PUBLIC_URL` (default `https://yahalagao.com`) is the address used in the "Open booking" link.
* Code: `yahalagao/mailer.py` (sending), `yahalagao/notify.py` (the message).

## Booking window (v3.4)
Slots can only be booked, and availability only looked up, up to **5 days ahead** (`MAX_ADVANCE_DAYS` in `yahalagao/service.py`, mirrored by `MAX_DAYS` in `static/app.js`).
The server enforces it (error `too_far`), so it can't be got around by calling the API directly.
Date is a calendar whose selectable days run from today to 5 days ahead (everything else is greyed out). Arrival time is a dropdown that only lists allowed times: for today from the next quarter hour onward, and for the last day only up to the current clock time. A saved or stale search outside that is moved to the nearest allowed choice.
To change the limit, change both constants.

## Search bar (v3.5)
The free-text "Mall or area" box is gone. Visitors pick a **city** by typing in a box that suggests cities as they type (the first field of a booking.com-style bar: city, date, arrival time, duration, vehicle, Search) and that city's malls are listed straight away.
With "All cities" the home page shows the featured malls, or the nearest ones once location is shared. Searches saved in an older browser session that still contain free text are ignored.

## Cancellation (v3.8)
Rules (all in `yahalagao/service.py`, constants `FREE_CANCEL_MINUTES = 60`, `GRACE_MINUTES = 5`):
- **Free** (full refund, fee and GST included) until 1 hour before the start time, and always for 5 minutes after paying.
- **Late** (less than 1 hour before the start): the first hour with its fee and GST is kept, the rest is refunded. A 1-hour booking gets nothing back.
- **Started**: can't be cancelled.
The rule is shown before paying (booking panel), on the confirmation page, in My bookings and in the confirmation email.

Where to cancel: **My bookings** (a "Cancel booking" link on each upcoming booking) and the **confirmation page** of a booking. Both open a sheet that shows the refund before the person confirms.
`POST /api/bookings/<id>/cancel` (owner only) cancels, marks the booking `cancelled` (`cancelled_at`, `refund_amount`, `refund_ref`), frees the slot at once and sends the cancellation email in the background (real emails only when Brevo is set up). Calling it twice refunds once.
Refunds are fake for now: `payments.refund()` is marked as the Razorpay plug-in point (refund API on the stored payment id).
Existing bookings paid before this version have no `paid_at`, so they get no 5-minute grace period, only the 1-hour rule.
