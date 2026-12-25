import pytest
from yahalagao import otp


@pytest.fixture(autouse=True)
def _otp_demo_mode(monkeypatch):
    """Tests never send real email: demo mode (code 123456) and no waiting between codes. The OTP tests put the real limits back."""
    monkeypatch.setenv("OTP_MODE", "demo")
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    monkeypatch.setattr(otp, "RESEND_GAP", 0)
    monkeypatch.setattr(otp, "IP_MAX_PER_HOUR", 10 ** 6)
    monkeypatch.setattr(otp, "MAX_SENDS_PER_HOUR", 10 ** 6)
    otp._ip_hits.clear()
