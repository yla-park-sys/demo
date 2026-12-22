import secrets


def charge(booking_id, amount_rupees, phone=None):
    """Fake payment: always succeeds.

    >>> RAZORPAY INTEGRATION POINT <<<
    Replace this function when going live:
      1. Server: client.order.create({"amount": amount_rupees*100, "currency": "INR", "receipt": code})
         and return order_id to the browser from a new endpoint (e.g. POST /api/bookings/<id>/order).
      2. Browser: open Razorpay Checkout with that order_id (replace the demo Pay button handler in static/app.js).
      3. Server: verify with client.utility.verify_payment_signature({...}) (and/or the payment.captured webhook),
         then mark the booking paid. Keep the 10-minute hold running until then.
    Return a payment reference string to store on the booking.
    """
    return "FAKE-" + secrets.token_hex(4).upper()
