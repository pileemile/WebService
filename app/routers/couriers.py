"""Bonus étape 9 : position du livreur.

PUT (et pas POST) : le livreur REMPLACE sa position courante. Envoyer deux fois la même position
donne le même état -> PUT est idempotent par nature, un renvoi réseau est sans danger.
On ne garde que la dernière position (le client veut savoir où est le livreur MAINTENANT).
La limite (2 envois / seconde / livreur) est appliquée dans ratelimit.py, avant la base.

Bloc 2 : un livreur n'envoie QUE sa propre position (id du jeton). La position est lisible par
le livreur lui-même, l'admin, et un client qui attend une commande confiée à ce livreur.
"""
import sqlite3

from fastapi import APIRouter, Depends

from ..db import get_db, utc_now_iso
from ..errors import ApiError
from ..policy import allow, current_principal, forbidden
from ..schemas import CourierPositionIn, CourierPositionOut, ErrorResponse
from ..security import Principal

router = APIRouter(tags=["couriers"])


def _courier_not_found(courier_id: int) -> ApiError:
    return ApiError(404, "COURIER_NOT_FOUND", f"Aucun livreur avec l'id {courier_id}.")


def _courier_exists(db: sqlite3.Connection, courier_id: int) -> None:
    if db.execute("SELECT 1 FROM couriers WHERE id = ?", (courier_id,)).fetchone() is None:
        raise _courier_not_found(courier_id)


def _can_see_position(db: sqlite3.Connection, principal: Principal, courier_id: int) -> bool:
    if principal.has_role("admin"):
        return True
    if principal.has_role("courier"):
        return principal.courier_id == courier_id
    if principal.has_role("client"):
        # Le client voit le livreur qui lui apporte une commande payée, pas encore livrée.
        return db.execute(
            "SELECT 1 FROM orders WHERE user_id = ? AND courier_id = ? AND status = 'paid' LIMIT 1",
            (principal.user_id, courier_id),
        ).fetchone() is not None
    return False


@router.put(
    "/couriers/{courier_id}/position",
    response_model=CourierPositionOut,
    responses={k: {"model": ErrorResponse} for k in (401, 403, 404, 422, 429)},
)
@allow("courier")
def put_position(
    courier_id: int,
    body: CourierPositionIn,
    principal: Principal = Depends(current_principal),
    db: sqlite3.Connection = Depends(get_db),
):
    if principal.courier_id != courier_id:
        raise forbidden("Un livreur ne peut envoyer que SA position.")
    _courier_exists(db, courier_id)
    recorded_at = utc_now_iso()
    db.execute(
        "INSERT INTO courier_positions (courier_id, lat, lng, recorded_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(courier_id) DO UPDATE SET lat = excluded.lat, lng = excluded.lng, "
        "recorded_at = excluded.recorded_at",
        (courier_id, body.lat, body.lng, recorded_at),
    )
    return {"courier_id": courier_id, "lat": body.lat, "lng": body.lng, "recorded_at": recorded_at}


@router.get(
    "/couriers/{courier_id}/position",
    response_model=CourierPositionOut,
    responses={k: {"model": ErrorResponse} for k in (401, 403, 404, 429)},
)
@allow("client", "courier", "admin")
def get_position(
    courier_id: int, principal: Principal = Depends(current_principal), db: sqlite3.Connection = Depends(get_db)
):
    # Pas le droit -> 404, comme un livreur inconnu : on ne suit pas un livreur qui ne nous livre pas.
    if not _can_see_position(db, principal, courier_id):
        raise _courier_not_found(courier_id)
    _courier_exists(db, courier_id)
    row = db.execute(
        "SELECT courier_id, lat, lng, recorded_at FROM courier_positions WHERE courier_id = ?", (courier_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "POSITION_NOT_FOUND", f"Le livreur {courier_id} n'a encore envoyé aucune position.")
    return dict(row)
