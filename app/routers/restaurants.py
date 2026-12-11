"""Restaurants : recherche (bloc 2, étape 8) et commandes d'un restaurant (bloc 2, étape 10)."""
import sqlite3

from fastapi import APIRouter, Depends, Query

from ..db import get_db
from ..errors import ApiError
from ..policy import allow, current_principal, forbidden
from ..schemas import ErrorResponse, OrderPage, RestaurantList
from ..security import Principal
from .orders import CURSOR_QUERY, LIMIT_QUERY, order_page

router = APIRouter(tags=["restaurants"])

SEARCH_MAX_RESULTS = 20


def like_pattern(text: str) -> str:
    """Texte tapé -> motif LIKE « contient ». % et _ tapés par l'utilisateur sont pris au pied de la
    lettre (échappés avec \\), sinon « % » seul renverrait toute la table."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@router.get(
    "/restaurants",
    response_model=RestaurantList,
    responses={k: {"model": ErrorResponse} for k in (401, 403, 422, 429)},
)
@allow("client", "courier", "admin")
def search_restaurants(
    q: str | None = Query(None, min_length=1, max_length=50, description="Partie du nom, ex. « piz »"),
    db: sqlite3.Connection = Depends(get_db),
):
    if q is None:
        rows = db.execute(
            "SELECT id, name, city FROM restaurants ORDER BY name LIMIT ?", (SEARCH_MAX_RESULTS,)
        ).fetchall()
    else:
        # LA ligne de l'étape 8 : le texte de la requête est FIXE, la valeur tapée voyage à part
        # (paramètre « ? »). La base la traite comme une donnée, jamais comme du SQL :
        # « ' OR '1'='1 » est cherché tel quel dans les noms, et ne correspond à aucun restaurant.
        rows = db.execute(
            "SELECT id, name, city FROM restaurants WHERE name LIKE ? ESCAPE '\\' ORDER BY name LIMIT ?",
            (like_pattern(q), SEARCH_MAX_RESULTS),
        ).fetchall()
    return {"data": [dict(r) for r in rows]}


@router.get(
    "/restaurants/{restaurant_id}/orders",
    response_model=OrderPage,
    responses={k: {"model": ErrorResponse} for k in (401, 403, 404, 422, 429)},
)
@allow("admin", scope="orders:read")
def list_restaurant_orders(
    restaurant_id: int,
    limit: int = LIMIT_QUERY,
    cursor: int | None = CURSOR_QUERY,
    principal: Principal = Depends(current_principal),
    db: sqlite3.Connection = Depends(get_db),
):
    """Lecture seule des commandes d'UN restaurant : admin, ou partenaire autorisé pour CE restaurant."""
    if principal.kind == "partner" and principal.restaurant_id != restaurant_id:
        raise forbidden("Ce jeton partenaire ne donne accès qu'aux commandes de son restaurant.")
    if db.execute("SELECT 1 FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone() is None:
        raise ApiError(404, "RESTAURANT_NOT_FOUND", f"Aucun restaurant avec l'id {restaurant_id}.")
    return order_page(db, "restaurant_id = ?", (restaurant_id,), limit, cursor)
