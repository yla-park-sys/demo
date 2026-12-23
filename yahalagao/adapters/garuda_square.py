from .base import MockMallAdapter

class GarudaSquare(MockMallAdapter):
    slug, name, area = "garuda-square", "Garuda Square", "Koramangala"
    distance_km, first_hour_rate, extra_hour_rate = 5.8, 30, 20
    lat, lng = 12.9352, 77.6245
    ZONES = {"Ground": (100, 4), "Basement 1": (100, 6), "Basement 2": (50, 4)}  # 14 of 250 free
