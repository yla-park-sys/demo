from .base import MockMallAdapter

class OrionCentral(MockMallAdapter):
    slug, name, area = "orion-central", "Orion Central", "Whitefield"
    distance_km, first_hour_rate, extra_hour_rate = 2.4, 40, 30
    lat, lng = 12.9698, 77.75
    ZONES = {"Ground": (200, 60), "Basement 1": (200, 52), "Basement 2": (200, 30)}  # 142 of 600 free
