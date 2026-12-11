"""Bloc 2, étapes 1, 2 et 6 : inscription et connexion."""
import logging
import sqlite3

from fastapi import APIRouter, Depends, Request

from .. import config, ratelimit, security
from ..db import get_db, utc_now_iso
from ..errors import ApiError
from ..policy import public, unauthorized
from ..schemas import ErrorResponse, LoginIn, MyProfile, RegisterIn, TokenOut

router = APIRouter(prefix="/auth", tags=["auth"])

# Journal de sécurité : on y note les échecs de connexion. JAMAIS le mot de passe tenté.
security_log = logging.getLogger("miamzy.security")

# Le même message, que le compte existe ou non : on ne révèle pas quels e-mails ont un compte.
BAD_CREDENTIALS = "E-mail ou mot de passe incorrect."


@router.post(
    "/register",
    status_code=201,
    response_model=MyProfile,
    responses={409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
)
@public
def register(body: RegisterIn, db: sqlite3.Connection = Depends(get_db)):
    """Crée un compte CLIENT. Le rôle n'est pas lu dans la requête : il est écrit en dur dans l'INSERT."""
    password_hash = security.hash_password(body.password)
    try:
        cur = db.execute(
            "INSERT INTO users (display_name, email, phone, password_hash, role, created_at) "
            "VALUES (?, ?, ?, ?, 'client', ?)",
            (body.display_name, body.email, body.phone, password_hash, utc_now_iso()),
        )
    except sqlite3.IntegrityError:
        raise ApiError(
            409,
            "EMAIL_ALREADY_USED",
            "Un compte existe déjà avec cet e-mail. Connectez-vous, ou utilisez une autre adresse.",
            [{"field": "body.email", "message": "déjà utilisé"}],
        )
    row = db.execute(
        "SELECT id, display_name, email, phone, role, created_at FROM users WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return dict(row)


def verify_credentials(
    db: sqlite3.Connection, email: str, password: str, ip: str
) -> tuple[sqlite3.Row | None, int | None]:
    """Vérifie e-mail + mot de passe, avec le blocage de l'étape 6. Partagé par la connexion et
    l'écran d'autorisation (bonus) : les échecs des deux portes s'additionnent.

    Renvoie (utilisateur, None) si c'est bon, (None, None) si c'est faux, (None, secondes) si bloqué.
    """
    email = email.strip().lower()
    keys = (f"email:{email}", f"ip:{ip}")

    # 1. Bloqué ? On refuse AVANT de vérifier le mot de passe : même le bon est refusé.
    retry_after = ratelimit.login_guard.retry_after(*keys)
    if retry_after is not None:
        security_log.warning("connexion refusée (blocage en cours) email=%s ip=%s retry_after=%ss", email, ip, retry_after)
        return None, retry_after

    # 2. Vérification. Requête paramétrée ; on ne lit que ce qui sert.
    user = db.execute(
        "SELECT id, password_hash, role, courier_id FROM users WHERE email = ?", (email,)
    ).fetchone()
    if user is None:
        security.burn_password_check(password)  # même durée que pour un compte existant
        ok = False
    else:
        ok = security.verify_password(user["password_hash"], password)

    if not ok:
        counts = ratelimit.login_guard.record_failure(*keys)
        security_log.warning(
            "échec de connexion email=%s ip=%s échecs_compte=%s/%s échecs_ip=%s/%s",
            email, ip,
            counts[keys[0]], config.LOGIN_MAX_FAILURES_PER_ACCOUNT,
            counts[keys[1]], config.LOGIN_MAX_FAILURES_PER_IP,
        )
        return None, None

    ratelimit.login_guard.record_success(keys[0])
    if security.password_hasher.check_needs_rehash(user["password_hash"]):
        # Paramètres Argon2 renforcés depuis la création du compte : on met l'empreinte à jour.
        db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (security.hash_password(password), user["id"]))
    return user, None


@router.post(
    "/login",
    response_model=TokenOut,
    responses={401: {"model": ErrorResponse}, 422: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
)
@public
def login(body: LoginIn, request: Request, db: sqlite3.Connection = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    user, retry_after = verify_credentials(db, body.email, body.password, ip)
    if retry_after is not None:
        raise ApiError(
            429,
            "TOO_MANY_LOGIN_ATTEMPTS",
            f"Trop d'échecs de connexion. Réessayez dans {retry_after} s.",
            headers={"Retry-After": str(retry_after)},
        )
    if user is None:
        raise unauthorized("INVALID_CREDENTIALS", BAD_CREDENTIALS)
    security_log.info("connexion réussie user_id=%s ip=%s", user["id"], ip)
    token, _ = security.create_user_token(user["id"], user["role"], user["courier_id"])
    return {"access_token": token, "token_type": "bearer", "expires_in": config.JWT_TTL_SECONDS}
