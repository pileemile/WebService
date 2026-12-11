"""Étape 6 : le compteur à l'entrée (+ bonus étape 9 : limite par livreur).

Algorithme : fenêtre fixe. Pour chaque client on garde (numéro de fenêtre, compteur).
- nouvelle fenêtre -> compteur remis à 0
- compteur > limite -> 429 + Retry-After (secondes avant la prochaine fenêtre)

Le contrôle est fait dans un middleware, donc AVANT le routage et AVANT toute ouverture de
connexion à la base : une requête refusée ne coûte rien à la base.

Limite connue : les compteurs sont en mémoire du processus. Avec 3 serveurs (ou plusieurs
workers uvicorn), chacun compte de son côté -> voir DECISIONS.md (réponse : Redis INCR + EXPIRE).

Bloc 2 : le client est identifié par son jeton VÉRIFIÉ (et plus par l'en-tête X-API-Key, que
n'importe qui pouvait changer à chaque requête pour repartir de zéro). + LoginGuard (étape 6).
"""
import math
import re
import threading
import time
from dataclasses import dataclass

from fastapi import Request

from . import config, security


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


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def client_identity(request: Request) -> str:
    """Qui compte-t-on ? L'utilisateur du jeton s'il est VALIDE, sinon l'adresse IP.

    Vérifier un JWT ne demande que du calcul (HMAC), pas la base : le compteur reste avant la base.
    Un jeton faux ou expiré ne donne pas un compteur neuf : on retombe sur l'IP.
    """
    principal = security.try_principal(request.headers.get("authorization"))
    if principal is not None:
        return principal.rate_limit_identity
    return f"ip:{client_ip(request)}"


def check(request: Request) -> Decision | None:
    path = request.url.path
    if path.startswith(_NOT_LIMITED):
        return None
    identity = client_identity(request)
    match = _COURIER_POSITION.match(path)
    if match and request.method == "PUT":
        # Compteur par livreur ET par appelant : un inconnu qui inonde la route du livreur 1
        # consomme son propre compteur, pas celui du vrai téléphone du livreur 1.
        return courier_limiter.hit(f"courier:{match.group(1)}:{identity}")
    return client_limiter.hit(identity)


# ------------------------------------------------------------------ Étape 6 (bloc 2) : connexion
@dataclass
class _Failures:
    timestamps: list[float]
    blocked_until: float = 0.0


class LoginGuard:
    """Compte les ÉCHECS de connexion, par compte et par IP, et bloque au-delà d'un seuil.

    - par compte (e-mail) : 5 échecs en 15 min -> compte bloqué 15 min, même pour le bon mot de passe.
      Protège UN compte contre un attaquant qui change d'IP (botnet).
    - par IP : 20 échecs en 15 min -> IP bloquée 15 min. Protège CONTRE une IP qui essaie un mot de passe
      courant sur des milliers de comptes différents (password spraying).
    Le compteur par e-mail existe aussi pour les e-mails inconnus : sinon le blocage révélerait
    quels comptes existent.
    """

    def __init__(self, clock=time.time):
        self.clock = clock
        self._failures: dict[str, _Failures] = {}
        self._lock = threading.Lock()

    def _limit(self, key: str) -> int:
        return config.LOGIN_MAX_FAILURES_PER_IP if key.startswith("ip:") else config.LOGIN_MAX_FAILURES_PER_ACCOUNT

    def retry_after(self, *keys: str) -> int | None:
        """Secondes de blocage restantes (la plus longue des clés), ou None si rien n'est bloqué."""
        now = self.clock()
        with self._lock:
            remaining = [f.blocked_until - now for k in keys if (f := self._failures.get(k)) and f.blocked_until > now]
        return max(1, math.ceil(max(remaining))) if remaining else None

    def record_failure(self, *keys: str) -> dict[str, int]:
        now = self.clock()
        counts = {}
        with self._lock:
            for key in keys:
                f = self._failures.setdefault(key, _Failures([]))
                f.timestamps = [t for t in f.timestamps if now - t < config.LOGIN_FAILURE_WINDOW_SECONDS]
                f.timestamps.append(now)
                if len(f.timestamps) >= self._limit(key):
                    f.blocked_until = now + config.LOGIN_BLOCK_SECONDS
                    f.timestamps = []
                counts[key] = len(f.timestamps) if f.blocked_until <= now else self._limit(key)
            if len(self._failures) > 10_000:  # ménage : on oublie ce qui n'est plus actif
                self._failures = {
                    k: v for k, v in self._failures.items()
                    if v.blocked_until > now or any(now - t < config.LOGIN_FAILURE_WINDOW_SECONDS for t in v.timestamps)
                }
        return counts

    def record_success(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()


login_guard = LoginGuard()


def reset_all() -> None:
    client_limiter.reset()
    courier_limiter.reset()
    login_guard.reset()
