"""Point d'entrée de l'API Miamzy.  Lancer : uvicorn app.main:app --reload"""
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request

from . import config, db, ratelimit
from .errors import error_response, register_error_handlers
from .policy import enforce_policy
from .routers import admin, auth, couriers, oauth, orders, restaurants, users

# Journaux : l'API écrit ses événements de sécurité (échecs de connexion...) sur la sortie d'erreur.
_log = logging.getLogger("miamzy")
if not _log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    _log.addHandler(_handler)
    _log.setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.jwt_secret()  # bloc 2, étape 9 : pas de clé de signature (ou trop courte) -> l'API refuse de démarrer
    conn = db.connect()
    try:
        db.init_schema(conn)  # crée les tables si elles n'existent pas (les données : python -m app.seed)
    finally:
        conn.close()
    yield


app = FastAPI(
    title="Miamzy API",
    version="2.1.0",
    description=(
        "API de livraison de repas Miamzy.\n\n"
        "- Prix : **centimes d'euro** (entiers). 1250 = 12,50 €\n"
        "- Dates : **ISO 8601 UTC**, ex. `2026-11-20T10:15:00Z`\n"
        "- Erreurs : toujours `{\"error\": {\"code\", \"message\", \"details\"}}`\n"
        "- Authentification : `POST /v1/auth/login` puis en-tête `Authorization: Bearer <jeton>` (15 min)\n"
        "- Limite : 100 requêtes / minute / client (utilisateur du jeton, sinon IP)"
    ),
    lifespan=lifespan,
    # Bloc 2 : contrôle d'accès GLOBAL, exécuté avant chaque route. Refus par défaut (voir policy.py).
    dependencies=[Depends(enforce_policy)],
)

register_error_handlers(app)


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    """Étape 6 : exécuté AVANT le routage -> une requête refusée n'ouvre aucune connexion à la base."""
    decision = ratelimit.check(request)
    if decision is not None and not decision.allowed:
        return error_response(
            429,
            "RATE_LIMITED",
            f"Trop de requêtes : limite de {decision.limit} atteinte. "
            f"Réessayez dans {decision.retry_after} s.",
            headers={
                "Retry-After": str(decision.retry_after),
                "X-RateLimit-Limit": str(decision.limit),
                "X-RateLimit-Remaining": "0",
            },
        )
    response = await call_next(request)
    if decision is not None:
        response.headers["X-RateLimit-Limit"] = str(decision.limit)
        response.headers["X-RateLimit-Remaining"] = str(decision.remaining)
    return response


# Tout est sous /v1 : on pourra un jour publier /v2 sans casser les applis installées.
app.include_router(auth.router, prefix="/v1")
app.include_router(orders.router, prefix="/v1")
app.include_router(users.router, prefix="/v1")
app.include_router(couriers.router, prefix="/v1")
app.include_router(restaurants.router, prefix="/v1")
app.include_router(admin.router, prefix="/v1")
app.include_router(oauth.router, prefix="/v1")      # bonus étape 12 : écran d'autorisation
app.include_router(oauth.me_router, prefix="/v1")
