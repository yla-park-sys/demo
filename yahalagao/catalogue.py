"""The malls shown in the app: ONE ROW PER MALL. To add a mall, add a row here (nothing else to edit).

Names, areas and the map pin (lat, lng = the building centre) are REAL, taken from Google Maps listings.
The parking NUMBERS and the PRICES are SIMULATED for the demo: a real adapter replaces them with the mall's own feed and tariff.
size: "L", "M" or "S" sets how many bays the simulated car park has. rates = (first hour, each extra hour) in rupees.
"""
import random

SIZES = {"L": (240, 240, 160), "M": (160, 160, 100), "S": (100, 100, 60)}
LEVELS = ("Ground", "Basement 1", "Basement 2")
# The featured malls on the home page are picked from these cities. Add "Chennai", "Pune"... here when you add their malls.
METROS = ("Mumbai", "Delhi", "Bengaluru", "Kolkata", "Hyderabad")
CITY_RATES = {"Mumbai": (60, 50), "Delhi": (50, 40), "Noida": (40, 30), "Kolkata": (40, 30), "Hyderabad": (40, 30), "Dhanbad": (20, 15)}

# slug, name, area, city, lat, lng, size
_ROWS = [
    ("phoenix-marketcity-mumbai", "Phoenix Marketcity", "Kurla", "Mumbai", 19.0863795, 72.8889774, "L"),
    ("inorbit-mall-malad", "Inorbit Mall Malad", "Malad West", "Mumbai", 19.1729281, 72.8359056, "M"),
    ("r-city-mall-ghatkopar", "R City Mall", "Ghatkopar West", "Mumbai", 19.0997277, 72.9166199, "L"),
    ("select-citywalk", "Select Citywalk", "Saket", "Delhi", 28.5284473, 77.2192121, "L"),
    ("dlf-promenade", "DLF Promenade", "Vasant Kunj", "Delhi", 28.5426694, 77.1558503, "M"),
    ("pacific-mall-tagore-garden", "Pacific Mall Tagore Garden", "Tagore Garden", "Delhi", 28.6423512, 77.1064208, "M"),
    ("dlf-mall-of-india", "DLF Mall of India", "Sector 18", "Noida", 28.5671429, 77.3211441, "L"),
    ("the-great-india-place", "The Great India Place", "Sector 38A", "Noida", 28.5669834, 77.3255143, "L"),
    ("logix-city-centre", "Logix City Centre", "Sector 32", "Noida", 28.5743497, 77.3542515, "M"),
    ("south-city-mall", "South City Mall", "Jadavpur", "Kolkata", 22.5015602, 88.3614681, "L"),
    ("quest-mall", "Quest Mall", "Park Circus", "Kolkata", 22.539092, 88.3656806, "M"),
    ("city-centre-salt-lake", "City Centre Salt Lake", "Salt Lake", "Kolkata", 22.5881164, 88.4082462, "M"),
    ("inorbit-mall-hyderabad", "Inorbit Mall", "Madhapur", "Hyderabad", 17.4335554, 78.3865168, "L"),
    ("forum-sujana-mall", "The Forum Sujana Mall", "Kukatpally", "Hyderabad", 17.4851292, 78.3874889, "M"),
    ("gvk-one-mall", "GVK One Mall", "Banjara Hills", "Hyderabad", 17.4192427, 78.448484, "M"),
    ("ozone-galleria-mall", "Ozone Galleria Mall", "Sugiadih", "Dhanbad", 23.820847, 86.4698238, "M"),
    ("centre-point-mall-dhanbad", "Centre Point Mall", "Bank More", "Dhanbad", 23.7879283, 86.417645, "S"),
    ("prabhatam-dhanbad", "Prabhatam", "Chanchani Colony", "Dhanbad", 23.8292225, 86.4332701, "S"),
]


def _zones(slug, size):
    """Simulated starting numbers: stable for a given mall, different between malls (some busy, some quiet)."""
    r = random.Random(slug)
    base = r.uniform(0.06, 0.6)
    return {lv: (t, max(1, min(t, round(t * min(0.95, max(0.02, base + r.uniform(-.08, .08)))))))
            for lv, t in zip(LEVELS, SIZES[size])}


# The first three keep the numbers and slugs they had before (live databases and tests refer to them).
CATALOGUE = [
    dict(slug="phoenix-marketcity", name="Phoenix Marketcity", area="Mahadevapura", city="Bengaluru", lat=12.9969543, lng=77.6965542,
         rates=(40, 30), zones={"Ground": (200, 60), "Basement 1": (200, 52), "Basement 2": (200, 30)}),   # 142 of 600 free
    dict(slug="vr-bengaluru", name="VR Bengaluru", area="Whitefield", city="Bengaluru", lat=12.9962927, lng=77.6953702,
         rates=(50, 40), zones={"Ground": (120, 70), "Basement 1": (120, 70), "Basement 2": (80, 50)}),     # 190 of 320 free
    dict(slug="lulu-mall", name="Lulu Mall Bengaluru", area="Rajajinagar", city="Bengaluru", lat=12.9812053, lng=77.5634649,
         rates=(30, 20), zones={"Ground": (100, 4), "Basement 1": (100, 6), "Basement 2": (50, 4)}),         # 14 of 250 free
] + [dict(slug=s, name=n, area=a, city=c, lat=la, lng=ln, rates=CITY_RATES[c], zones=_zones(s, z)) for s, n, a, c, la, ln, z in _ROWS]
