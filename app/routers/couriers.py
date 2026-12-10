"""Bonus étape 9 : position du livreur.

PUT (et pas POST) : le livreur REMPLACE sa position courante. Envoyer deux fois la même position
donne le même état -> PUT est idempotent par nature, un renvoi réseau est sans danger.
On ne garde que la dernière position (le client veut savoir où est le livreur MAINTENANT).
La limite (2 envois / seconde / livreur) est appliquée dans ratelimit.py, avant la base.
"""
import sqlite3

from fastapi import APIRouter, Depends

from ..db import get_db, utc_now_iso
from ..errors import ApiError
from ..schemas import CourierPositionIn, CourierPositionOut, ErrorResponse

router = APIRouter(tags=["couriers"])


def _courier_exists(db: sqlite3.Connection, courier_id: int) -> None:
    if db.execute("SELECT 1 FROM couriers WHERE id = ?", (courier_id,)).fetchone() is None:
        raise ApiError(404, "COURIER_NOT_FOUND", f"Aucun livreur avec l'id {courier_id}.")


@router.put(
    "/couriers/{courier_id}/position",
    response_model=CourierPositionOut,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
)
def put_position(courier_id: int, body: CourierPositionIn, db: sqlite3.Connection = Depends(get_db)):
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
    responses={404: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
)
def get_position(courier_id: int, db: sqlite3.Connection = Depends(get_db)):
    _courier_exists(db, courier_id)
    row = db.execute(
        "SELECT courier_id, lat, lng, recorded_at FROM courier_positions WHERE courier_id = ?", (courier_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "POSITION_NOT_FOUND", f"Le livreur {courier_id} n'a encore envoyé aucune position.")
    return dict(row)
