import threading, time
from .orion_central import OrionCentral
from .lakeview_mall import LakeviewMall
from .garuda_square import GarudaSquare

ADAPTERS = {a.slug: a() for a in (OrionCentral, LakeviewMall, GarudaSquare)}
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
