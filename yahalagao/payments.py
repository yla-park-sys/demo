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


def refund(booking_id, amount_rupees, payment_ref=None):
    """Fake refund: always succeeds.

    >>> RAZORPAY INTEGRATION POINT <<<
    When going live call client.payment.refund(payment_id, {"amount": amount_rupees*100}) with the Razorpay payment id that
    was stored as `payment_ref` at charge time, and keep the returned refund id. The money goes back to the original
    payment method, normally in 5-7 working days. Do this outside the database lock (it is a network call) and record the
    result on the booking.
    Return a refund reference string, or None when there is nothing to refund.
    """
    return ("REFUND-" + secrets.token_hex(4).upper()) if amount_rupees > 0 else None
