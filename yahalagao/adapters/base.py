"""Common mall adapter format.

Every mall gets one module that subclasses MockMallAdapter and returns availability as:
  {"slug", "total", "free", "zones": [{"name","total","free"}], "updated_at": epoch_seconds}
For the demo the numbers are random-walked every 10s. A real adapter would call the mall's
own parking system here (HTTP/SDK) and map the response into the same dict.
"""
import random, threading, time


class FeedDown(Exception):
    pass


class MockMallAdapter:
    slug = name = area = ""
    distance_km = 0.0
    lat = lng = 0.0      # map pin (approximate area centre for the demo malls: replace with the real entrance)
    first_hour_rate = 40
    extra_hour_rate = 30
    ZONES = {}  # zone name -> (total, initial_free)

    def __init__(self):
        self._lock = threading.Lock()
        self._free = {n: f for n, (t, f) in self.ZONES.items()}
        self.down = False
        self._snap = self._build()

    def _build(self):
        zones = [{"name": n, "total": t, "free": self._free[n]} for n, (t, _) in self.ZONES.items()]
        return {"slug": self.slug, "total": sum(z["total"] for z in zones),
                "free": sum(z["free"] for z in zones), "zones": zones, "updated_at": time.time()}

    def tick(self):
        """Simulate cars coming and going. Called every 10s. Frozen while the feed is 'down'."""
        if self.down:
            return
        with self._lock:
            for n, (total, _) in self.ZONES.items():
                self._free[n] = max(0, min(total, self._free[n] + random.randint(-8, 8)))
            self._snap = self._build()

    def get_availability(self):
        if self.down:
            raise FeedDown(f"{self.name} feed is not responding")
        with self._lock:
            return dict(self._snap)

    def last_known(self):
        with self._lock:
            return dict(self._snap)
