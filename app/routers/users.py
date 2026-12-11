"""Besoin 5 : profil utilisateur, sans fuite (étape 5).

Bloc 2, étape 4 : un utilisateur ne consulte que SON profil (l'admin : tous).
Bloc 2, étape 7 : il ne peut modifier que son nom affiché et son téléphone. Jamais son rôle.
"""
import sqlite3

from fastapi import APIRouter, Depends

from ..db import get_db
from ..errors import ApiError
from ..policy import allow, current_principal
from ..schemas import ErrorResponse, MyProfile, ProfileUpdate, UserProfile
from ..security import Principal

router = APIRouter(tags=["users"])

MY_PROFILE_COLUMNS = "id, display_name, email, phone, role, created_at"
AUTH_ERRORS = {401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 429: {"model": ErrorResponse}}


def _my_profile(db: sqlite3.Connection, user_id: int) -> dict:
    row = db.execute(f"SELECT {MY_PROFILE_COLUMNS} FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:  # compte supprimé depuis l'émission du jeton
        raise ApiError(404, "USER_NOT_FOUND", "Votre compte n'existe plus.")
    return dict(row)


# Déclarée AVANT /users/{user_id} : sinon « me » serait lu comme un id.
@router.get("/users/me", response_model=MyProfile, responses=AUTH_ERRORS)
@allow("client", "courier", "admin")
def get_me(principal: Principal = Depends(current_principal), db: sqlite3.Connection = Depends(get_db)):
    return _my_profile(db, principal.user_id)


@router.patch("/users/me", response_model=MyProfile, responses={**AUTH_ERRORS, 422: {"model": ErrorResponse}})
@allow("client", "courier", "admin")
def update_me(
    body: ProfileUpdate,
    principal: Principal = Depends(current_principal),
    db: sqlite3.Connection = Depends(get_db),
):
    # Liste blanche : seuls les champs du schéma ProfileUpdate arrivent ici ("role" -> 422, rien n'est modifié).
    # Chaque colonne est écrite à la main : jamais de nom de colonne venu de la requête (cas 9).
    changes = body.model_dump(exclude_unset=True)
    if changes.get("display_name") is not None:
        db.execute("UPDATE users SET display_name = ? WHERE id = ?", (changes["display_name"], principal.user_id))
    if "phone" in changes:
        db.execute("UPDATE users SET phone = ? WHERE id = ?", (changes["phone"], principal.user_id))
    return _my_profile(db, principal.user_id)


@router.get(
    "/users/{user_id}",
    response_model=UserProfile,  # 2e barrière : même si on ajoutait une colonne au SELECT, elle serait filtrée
    responses={**AUTH_ERRORS, 404: {"model": ErrorResponse}},
)
@allow("client", "courier", "admin")
def get_user(user_id: int, principal: Principal = Depends(current_principal), db: sqlite3.Connection = Depends(get_db)):
    # Bloc 2 : le profil d'un autre -> 404, la même réponse que pour un id qui n'existe pas.
    if not principal.has_role("admin") and user_id != principal.user_id:
        raise ApiError(404, "USER_NOT_FOUND", f"Aucun utilisateur avec l'id {user_id}.")
    # 1re barrière : on ne LIT même pas email, phone ni password_hash (jamais de SELECT *).
    row = db.execute(
        "SELECT id, display_name, created_at FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "USER_NOT_FOUND", f"Aucun utilisateur avec l'id {user_id}.")
    return {"id": row["id"], "display_name": row["display_name"], "created_at": row["created_at"]}
