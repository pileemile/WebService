"""Bloc 2, étapes 5 et 10 : routes réservées à l'administrateur.

Toutes les routes de ce fichier portent @allow("admin") : client ou livreur -> 403, sans jeton -> 401.
"""
import secrets
import sqlite3

from fastapi import APIRouter, Depends, Query, Response

from .. import security
from ..db import get_db, iso_from_timestamp, utc_now_iso
from ..errors import ApiError
from ..policy import allow
from ..schemas import ErrorResponse, OrderPage, OrderStatus, PartnerTokenCreate, PartnerTokenInfo, PartnerTokenIssued
from .orders import CURSOR_QUERY, LIMIT_QUERY, order_page

router = APIRouter(prefix="/admin", tags=["admin"])

ADMIN_ERRORS = {k: {"model": ErrorResponse} for k in (401, 403, 422, 429)}
PARTNER_COLUMNS = "id, partner_name, restaurant_id, scope, created_at, expires_at, revoked_at"
PARTNER_SCOPE = "orders:read"


@router.get("/orders", response_model=OrderPage, responses=ADMIN_ERRORS)
@allow("admin")
def admin_list_orders(
    limit: int = LIMIT_QUERY,
    cursor: int | None = CURSOR_QUERY,
    status: OrderStatus | None = Query(None, description="Filtre facultatif sur le statut"),
    db: sqlite3.Connection = Depends(get_db),
):
    """Toutes les commandes de tous les clients."""
    if status is None:
        return order_page(db, "1 = 1", (), limit, cursor)
    return order_page(db, "status = ?", (status,), limit, cursor)


@router.post("/partner-tokens", status_code=201, response_model=PartnerTokenIssued,
             responses={**ADMIN_ERRORS, 404: {"model": ErrorResponse}})
@allow("admin")
def issue_partner_token(body: PartnerTokenCreate, db: sqlite3.Connection = Depends(get_db)):
    """Émet un jeton limité : À QUI (ce partenaire), À QUOI (lire les commandes de CE restaurant),
    POUR COMBIEN DE TEMPS (30 jours, révocable avant)."""
    if db.execute("SELECT 1 FROM restaurants WHERE id = ?", (body.restaurant_id,)).fetchone() is None:
        raise ApiError(404, "RESTAURANT_NOT_FOUND", f"Aucun restaurant avec l'id {body.restaurant_id}.")
    jti = secrets.token_urlsafe(16)
    cur = db.execute(
        "INSERT INTO partner_tokens (partner_name, restaurant_id, scope, jti, created_at, expires_at) "
        "VALUES (?, ?, ?, ?, ?, '')",
        (body.partner_name, body.restaurant_id, PARTNER_SCOPE, jti, utc_now_iso()),
    )
    token, exp = security.create_partner_token(cur.lastrowid, body.restaurant_id, PARTNER_SCOPE, jti)
    db.execute("UPDATE partner_tokens SET expires_at = ? WHERE id = ?", (iso_from_timestamp(exp), cur.lastrowid))
    row = db.execute(f"SELECT {PARTNER_COLUMNS} FROM partner_tokens WHERE id = ?", (cur.lastrowid,)).fetchone()
    # Le jeton n'est montré qu'ici, une seule fois. La base ne garde que son jti.
    return {**dict(row), "access_token": token}


@router.get("/partner-tokens", response_model=list[PartnerTokenInfo], responses=ADMIN_ERRORS)
@allow("admin")
def list_partner_tokens(db: sqlite3.Connection = Depends(get_db)):
    return [dict(r) for r in db.execute(f"SELECT {PARTNER_COLUMNS} FROM partner_tokens ORDER BY id").fetchall()]


@router.delete("/partner-tokens/{token_id}", status_code=204, responses={**ADMIN_ERRORS, 404: {"model": ErrorResponse}})
@allow("admin")
def revoke_partner_token(token_id: int, db: sqlite3.Connection = Depends(get_db)):
    """Retire l'accès à CE partenaire. Les autres jetons ne sont pas touchés, la clé de signature non plus."""
    cur = db.execute(
        "UPDATE partner_tokens SET revoked_at = COALESCE(revoked_at, ?) WHERE id = ?", (utc_now_iso(), token_id)
    )
    if cur.rowcount == 0:
        raise ApiError(404, "PARTNER_TOKEN_NOT_FOUND", f"Aucun jeton partenaire avec l'id {token_id}.")
    return Response(status_code=204)
