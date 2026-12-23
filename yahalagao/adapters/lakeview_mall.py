from .base import MockMallAdapter

class LakeviewMall(MockMallAdapter):
    slug, name, area = "lakeview-mall", "Lakeview Mall", "Indiranagar"
    distance_km, first_hour_rate, extra_hour_rate = 4.1, 50, 40
    lat, lng = 12.9784, 77.6408
    ZONES = {"Ground": (120, 70), "Basement 1": (120, 70), "Basement 2": (80, 50)}  # 190 of 320 free
