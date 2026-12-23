"""One adapter per mall, built from yahalagao/catalogue.py. A real mall feed subclasses MockMallAdapter and replaces the numbers."""
import threading, time
from .base import MockMallAdapter
from ..catalogue import CATALOGUE


def _make(m):
    return type("".join(p.title() for p in m["slug"].split("-")), (MockMallAdapter,), dict(
        slug=m["slug"], name=m["name"], area=m["area"], city=m["city"], lat=m["lat"], lng=m["lng"],
        first_hour_rate=m["rates"][0], extra_hour_rate=m["rates"][1], ZONES=m["zones"]))


ADAPTERS = {m["slug"]: _make(m)() for m in CATALOGUE}
_started = False


def start_simulator(interval=10):
    """Change every mall's counts randomly every `interval` seconds (demo only)."""
    global _started
    if _started:
        return
    _started = True

    def loop():
        while True:
            time.sleep(interval)
            for a in ADAPTERS.values():
                a.tick()
    threading.Thread(target=loop, daemon=True, name="mall-simulator").start()
