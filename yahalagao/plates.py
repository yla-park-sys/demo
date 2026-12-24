"""Indian vehicle registration number check.

Accepted formats (spaces and dashes are ignored, case does not matter):
  * Standard RTO series : KA 01 AB 1234   state code + 1-2 digit RTO + 1-3 letters + 4 digits
                          (older single-digit RTO like "DL 1 C 9999" is fine)
  * Bharat (BH) series  : 22 BH 1234 AA   2-digit year + BH + 4 digits + 1-2 letters (no I or O)
This checks the *shape* only. It cannot tell whether a number was really issued (that needs the Vahan database).
"""
import re

# State / UT codes in use today, plus the retired ones that are still on the road (DN, OR).
STATE_CODES = ("AN AP AR AS BR CG CH DD DL DN GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL OD OR PB PY RJ SK TN TR TS "
               "UK UP WB").split()

_STD = re.compile(r"^(" + "|".join(STATE_CODES) + r")(\d{1,2})([A-Z]{1,3})(\d{4})$")
_BH = re.compile(r"^(\d{2})BH(\d{4})([A-HJ-NP-Z]{1,2})$")

MESSAGE = "Enter a valid vehicle number, like KA 01 AB 1234 or 22 BH 1234 AA."


def parse(raw):
    """Return (key, shown) for a valid plate, else None. key has no spaces; shown is spaced the usual way."""
    key = re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())
    m = _STD.match(key)
    if m and int(m.group(2)) > 0 and int(m.group(4)) > 0:
        st, rto, ser, num = m.groups()
        return key, f"{st} {rto.zfill(2)} {ser} {num}"
    m = _BH.match(key)
    if m and int(m.group(2)) > 0:
        yy, num, ser = m.groups()
        return key, f"{yy} BH {num} {ser}"
    return None
