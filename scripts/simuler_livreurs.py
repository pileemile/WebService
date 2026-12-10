"""Bonus étape 9 : deux livreurs simulés en parallèle pendant 3 secondes.

- livreur 1 : téléphone détraqué, 50 positions / seconde  -> doit recevoir des 429
- livreur 2 : téléphone normal, 1 position / seconde (au lieu de 5 s, pour la démo) -> que des 200

Usage : python scripts/simuler_livreurs.py [URL_DE_BASE]
"""
import sys
import threading
import time
from collections import Counter

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
DURATION = 3.0
results: dict[str, Counter] = {}


def courier(courier_id: int, per_second: float) -> None:
    name = f"livreur {courier_id} ({per_second:g}/s)"
    results[name] = Counter()
    lat, lng = 48.85, 2.35
    end = time.monotonic() + DURATION
    with httpx.Client(base_url=BASE) as http:
        while time.monotonic() < end:
            lat += 0.0001
            r = http.put(f"/v1/couriers/{courier_id}/position", json={"lat": lat, "lng": lng})
            results[name][r.status_code] += 1
            time.sleep(1 / per_second)


threads = [threading.Thread(target=courier, args=(1, 50)), threading.Thread(target=courier, args=(2, 1))]
for t in threads:
    t.start()
for t in threads:
    t.join()

for name, counter in results.items():
    print(f"{name:22} -> " + ", ".join(f"{code}: {n}" for code, n in sorted(counter.items())))

with httpx.Client(base_url=BASE) as http:
    print("Lecture côté client, position du livreur 2 :", http.get("/v1/couriers/2/position").json())
