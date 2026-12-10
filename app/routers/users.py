"""Besoin 5 : profil utilisateur, sans fuite (étape 5)."""
import sqlite3

from fastapi import APIRouter, Depends

from ..db import get_db
from ..errors import ApiError
from ..schemas import ErrorResponse, UserProfile

router = APIRouter(tags=["users"])


@router.get(
    "/users/{user_id}",
    response_model=UserProfile,  # 2e barrière : même si on ajoutait une colonne au SELECT, elle serait filtrée
    responses={404: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
)
def get_user(user_id: int, db: sqlite3.Connection = Depends(get_db)):
    # 1re barrière : on ne LIT même pas email, phone ni password_hash (jamais de SELECT *).
    row = db.execute(
        "SELECT id, display_name, created_at FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "USER_NOT_FOUND", f"Aucun utilisateur avec l'id {user_id}.")
    return {"id": row["id"], "display_name": row["display_name"], "created_at": row["created_at"]}
