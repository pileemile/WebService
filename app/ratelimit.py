"""Étape 6 : le compteur à l'entrée (+ bonus étape 9 : limite par livreur).

Algorithme : fenêtre fixe. Pour chaque client on garde (numéro de fenêtre, compteur).
- nouvelle fenêtre -> compteur remis à 0
- compteur > limite -> 429 + Retry-After (secondes avant la prochaine fenêtre)

Le contrôle est fait dans un middleware, donc AVANT le routage et AVANT toute ouverture de
connexion à la base : une requête refusée ne coûte rien à la base.

Limite connue : les compteurs sont en mémoire du processus. Avec 3 serveurs (ou plusieurs
workers uvicorn), chacun compte de son côté -> voir DECISIONS.md (réponse : Redis INCR + EXPIRE).
"""
import math
import re
import threading
import time
from dataclasses import dataclass

from fastapi import Request

from . import config


@dataclass
class Decision:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int


class FixedWindowLimiter:
    def __init__(self, limit: int, window_seconds: int, clock=time.time):
        self.limit = limit
        self.window_seconds = window_seconds
        self.clock = clock  # remplaçable dans les tests pour figer le temps
        self._counters: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> Decision:
        now = self.clock()
        window_id = int(now // self.window_seconds)
        with self._lock:
            current_window, count = self._counters.get(key, (window_id, 0))
            if current_window != window_id:
                count = 0
            count += 1
            self._counters[key] = (window_id, count)
            if len(self._counters) > 10_000:  # ménage : on oublie les fenêtres terminées
                self._counters = {k: v for k, v in self._counters.items() if v[0] == window_id}
        retry_after = max(1, math.ceil((window_id + 1) * self.window_seconds - now))
        return Decision(
            allowed=count <= self.limit,
            limit=self.limit,
            remaining=max(0, self.limit - count),
            retry_after=retry_after,
        )

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()


# Un compteur par client pour toute l'API.
client_limiter = FixedWindowLimiter(config.RATE_LIMIT_REQUESTS, config.RATE_LIMIT_WINDOW_SECONDS)
# Un compteur par LIVREUR pour l'envoi de position (bonus) : un livreur bavard ne gêne pas les autres.
courier_limiter = FixedWindowLimiter(config.COURIER_LIMIT_REQUESTS, config.COURIER_LIMIT_WINDOW_SECONDS)

_COURIER_POSITION = re.compile(r"^/v1/couriers/(\d+)/position$")
_NOT_LIMITED = ("/docs", "/redoc", "/openapi.json")


def client_identity(request: Request) -> str:
    """Qui compte-t-on ? La clé d'API si le client en envoie une, sinon son adresse IP.

    Pas encore d'authentification (bloc 2) : la clé n'est pas vérifiée pour l'instant.
    """
    api_key = request.headers.get("x-api-key")
    if api_key:
        return f"key:{api_key}"
    return f"ip:{request.client.host if request.client else 'unknown'}"


def check(request: Request) -> Decision | None:
    path = request.url.path
    if path.startswith(_NOT_LIMITED):
        return None
    match = _COURIER_POSITION.match(path)
    if match and request.method == "PUT":
        return courier_limiter.hit(f"courier:{match.group(1)}")
    return client_limiter.hit(client_identity(request))


def reset_all() -> None:
    client_limiter.reset()
    courier_limiter.reset()
