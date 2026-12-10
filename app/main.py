"""Point d'entrée de l'API Miamzy.  Lancer : uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from . import db, ratelimit
from .errors import error_response, register_error_handlers
from .routers import couriers, orders, users


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = db.connect()
    try:
        db.init_schema(conn)  # crée les tables si elles n'existent pas (les données : python -m app.seed)
    finally:
        conn.close()
    yield


app = FastAPI(
    title="Miamzy API",
    version="1.1.0",
    description=(
        "API de livraison de repas Miamzy.\n\n"
        "- Prix : **centimes d'euro** (entiers). 1250 = 12,50 €\n"
        "- Dates : **ISO 8601 UTC**, ex. `2026-11-20T10:15:00Z`\n"
        "- Erreurs : toujours `{\"error\": {\"code\", \"message\", \"details\"}}`\n"
        "- Limite : 100 requêtes / minute / client (en-tête `X-API-Key`, sinon IP)"
    ),
    lifespan=lifespan,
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
app.include_router(orders.router, prefix="/v1")
app.include_router(users.router, prefix="/v1")
app.include_router(couriers.router, prefix="/v1")
