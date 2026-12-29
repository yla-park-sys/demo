"""Booking confirmation email, sent once when a booking becomes paid."""
import os
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import quote
from . import mailer, otp

IST = timezone(timedelta(hours=5, minutes=30))          # every mall is in India (no daylight saving)


def _when(ts):
    return datetime.fromtimestamp(ts, IST).strftime("%a %d %b %Y, %I:%M %p").replace(" 0", " ", 1)


def _hours(b):
    h = (b["end_ts"] - b["start_ts"]) / 3600
    return f"{h:g} hour{'' if h == 1 else 's'}"


def should_send():
    """Real emails only when email is really set up (same switch as login codes): never in demo mode or without a Brevo key."""
    return mailer.configured() and otp.mode() == "email"


def content(b, name=None):
    """b: booking dict (code, id, mall_name, mall_area, mall_lat, mall_lng, zone_name, slot_label, vehicle_no, start_ts, end_ts, amount, payment_ref)."""
    base = os.environ.get("PUBLIC_URL", "https://yahalagao.com").rstrip("/")
    link = f"{base}/#/confirm/{b['id']}"
    maps = f"https://www.google.com/maps/dir/?api=1&destination={quote(str(b['mall_lat']) + ',' + str(b['mall_lng']))}"
    demo = str(b.get("payment_ref") or "").startswith("FAKE-")
    hi = f"Hi {name}," if name else "Hi,"
    rows = [("Booking ID", b["code"]), ("Mall", f"{b['mall_name']}, {b['mall_area']}"), ("Slot", f"{b['zone_name']} · {b['slot_label']}"),
            ("Vehicle", b["vehicle_no"] or "-"), ("From", _when(b["start_ts"])), ("Until", _when(b["end_ts"])), ("Duration", _hours(b)),
            ("Amount", f"₹{b['amount']:,}")]
    c = b.get("cancel") or {}
    policy = f"Free cancellation until {_when(c['free_until'])}. You can cancel from My bookings." if c.get("kind") == "free" else ""
    note = "This is a preview booking, so no real payment was taken." if demo else ""
    text = "\n".join([hi, "", f"Your parking at {b['mall_name']} is confirmed.", ""] + [f"{k}: {v}" for k, v in rows] +
                     ([""] + [note] if note else []) + ([""] + [policy] if policy else []) +
                     ["", f"Show the QR code from your booking at the gate: {link}", f"Directions: {maps}", "",
                      "Need help? Just reply to this email.", "Yahalagao - live mall parking"])
    tr = "".join(f'<tr><td style="padding:7px 0;color:#52606d;font-size:14px;width:38%">{escape(k)}</td>'
                 f'<td style="padding:7px 0;font-size:15px;font-weight:600;color:#1f2933">{escape(str(v))}</td></tr>' for k, v in rows)
    html = f"""<!doctype html><html><body style="margin:0;background:#f3f6f6;font-family:Arial,Helvetica,sans-serif;color:#1f2933">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6f6;padding:24px 12px"><tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;background:#ffffff;border-radius:14px;overflow:hidden">
<tr><td style="background:#0f766e;padding:18px 24px;color:#ffffff;font-size:20px;font-weight:700">Yahalagao</td></tr>
<tr><td style="padding:24px 24px 4px;font-size:20px;font-weight:700">Booking confirmed ✓</td></tr>
<tr><td style="padding:4px 24px 12px;font-size:15px;line-height:1.5;color:#3e4c59">{escape(hi)}<br>Your parking at <b>{escape(b['mall_name'])}</b> is confirmed.</td></tr>
<tr><td style="padding:0 24px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-top:1px solid #e4e7eb;border-bottom:1px solid #e4e7eb">{tr}</table></td></tr>
{f'<tr><td style="padding:12px 24px 0;font-size:13px;color:#b45309">{escape(note)}</td></tr>' if note else ''}
{f'<tr><td style="padding:12px 24px 0;font-size:13px;color:#3e4c59">{escape(policy)}</td></tr>' if policy else ''}
<tr><td align="center" style="padding:22px 24px 8px"><a href="{escape(link)}" style="display:inline-block;background:#0f766e;color:#ffffff;text-decoration:none;font-weight:700;font-size:16px;padding:13px 26px;border-radius:10px">Open booking and QR code</a></td></tr>
<tr><td align="center" style="padding:0 24px 20px;font-size:14px"><a href="{escape(maps)}" style="color:#0f766e;font-weight:600">Get directions</a></td></tr>
<tr><td style="padding:14px 24px;background:#f8fafa;font-size:12px;color:#7b8794;line-height:1.5">Need help? Just reply to this email. Yahalagao - live mall parking</td></tr>
</table></td></tr></table></body></html>"""
    return f"Parking confirmed: {b['mall_name']}, {_when(b['start_ts'])}", html, text


def send_confirmation(to, b, name=None):
    subject, html, text = content(b, name)
    mailer.deliver(to, subject, html, text)


def cancellation_content(b, name=None):
    """b: the cancelled booking dict (as booking_json gives it, with refund_amount)."""
    base = os.environ.get("PUBLIC_URL", "https://yahalagao.com").rstrip("/")
    link = f"{base}/#/bookings"
    demo = str(b.get("payment_ref") or "").startswith("FAKE-")
    refund = b.get("refund_amount") or 0
    hi = f"Hi {name}," if name else "Hi,"
    if refund and demo:
        money = f"This was a preview booking, so no real money was charged and none will be refunded. In a live booking the refund would be ₹{refund:,}."
    elif refund:
        money = f"₹{refund:,} will be refunded to your original payment method, usually within 5 to 7 working days."
    else:
        money = "This cancellation was too close to the start time for a refund."
    rows = [("Booking ID", b["code"]), ("Mall", f"{b['mall_name']}, {b['mall_area']}"), ("Slot", f"{b['zone_name']} · {b['slot_label']}"),
            ("Was for", _when(b["start_ts"])), ("Paid", f"₹{b['amount']:,}"), ("Refund", f"₹{refund:,}")]
    text = "\n".join([hi, "", f"Your booking {b['code']} at {b['mall_name']} is cancelled and the slot has been released.", ""] +
                     [f"{k}: {v}" for k, v in rows] + ["", money, "", f"Need parking again? {base}", "", "Need help? Just reply to this email.", "Yahalagao - live mall parking"])
    tr = "".join(f'<tr><td style="padding:7px 0;color:#52606d;font-size:14px;width:38%">{escape(k)}</td>'
                 f'<td style="padding:7px 0;font-size:15px;font-weight:600;color:#1f2933">{escape(str(v))}</td></tr>' for k, v in rows)
    html = f"""<!doctype html><html><body style="margin:0;background:#f3f6f6;font-family:Arial,Helvetica,sans-serif;color:#1f2933">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6f6;padding:24px 12px"><tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;background:#ffffff;border-radius:14px;overflow:hidden">
<tr><td style="background:#0f766e;padding:18px 24px;color:#ffffff;font-size:20px;font-weight:700">Yahalagao</td></tr>
<tr><td style="padding:24px 24px 4px;font-size:20px;font-weight:700">Booking cancelled</td></tr>
<tr><td style="padding:4px 24px 12px;font-size:15px;line-height:1.5;color:#3e4c59">{escape(hi)}<br>Your booking at <b>{escape(b['mall_name'])}</b> is cancelled and the slot has been released.</td></tr>
<tr><td style="padding:0 24px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-top:1px solid #e4e7eb;border-bottom:1px solid #e4e7eb">{tr}</table></td></tr>
<tr><td style="padding:14px 24px 0;font-size:14px;line-height:1.5;color:#3e4c59">{escape(money)}</td></tr>
<tr><td align="center" style="padding:22px 24px 20px"><a href="{escape(base)}" style="display:inline-block;background:#0f766e;color:#ffffff;text-decoration:none;font-weight:700;font-size:16px;padding:13px 26px;border-radius:10px">Find parking again</a></td></tr>
<tr><td style="padding:14px 24px;background:#f8fafa;font-size:12px;color:#7b8794;line-height:1.5">Need help? Just reply to this email. Yahalagao - live mall parking</td></tr>
</table></td></tr></table></body></html>"""
    return f"Booking cancelled: {b['mall_name']}, {_when(b['start_ts'])}", html, text


def send_cancellation(to, b, name=None):
    subject, html, text = cancellation_content(b, name)
    mailer.deliver(to, subject, html, text)
