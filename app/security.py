"""Bloc 2 : mots de passe (étape 1) et jetons (étapes 2, 3 et 10).

Deux règles tiennent tout ce fichier :
- un mot de passe ne se stocke jamais : on stocke une empreinte Argon2id, lente et salée ;
- un jeton ne se LIT pas, il se VÉRIFIE : signature, algorithme, émetteur, audience, expiration.
"""
import secrets
import time
from dataclasses import dataclass, field

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from . import config

# ------------------------------------------------------------------ Étape 1 : mots de passe
# Argon2id : gagnant de la Password Hashing Competition, recommandé par l'OWASP.
# Il est LENT exprès (~50 ms) et gourmand en mémoire (64 Mo) : un attaquant qui vole la base ne peut
# tester que quelques dizaines de mots de passe par seconde et par cœur, contre des milliards avec SHA-256.
# Le sel (aléatoire, différent pour chaque compte) est inclus dans l'empreinte stockée.
password_hasher = PasswordHasher()

_dummy_hash: str | None = None


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def burn_password_check(password: str) -> None:
    """Compte inconnu : on vérifie quand même un mot de passe, pour que la réponse prenne le même temps.

    Sinon, mesurer le temps de réponse suffirait à savoir si un e-mail a un compte (énumération).
    """
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = password_hasher.hash(secrets.token_urlsafe(16))
    verify_password(_dummy_hash, password)


# ------------------------------------------------------------------ Étapes 2, 3, 10 : jetons
class TokenError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Principal:
    """Qui fait la requête, tel que le dit un jeton VÉRIFIÉ."""

    kind: str  # "user", "partner" (étape 10) ou "delegated" (étape 12 : appli autorisée par un client)
    user_id: int | None = None
    role: str | None = None
    courier_id: int | None = None
    partner_token_id: int | None = None
    restaurant_id: int | None = None
    scopes: frozenset[str] = field(default_factory=frozenset)
    jti: str | None = None
    grant_id: int | None = None
    client_id: str | None = None

    @property
    def is_user(self) -> bool:
        return self.kind == "user"

    def has_role(self, *roles: str) -> bool:
        return self.is_user and self.role in roles

    @property
    def rate_limit_identity(self) -> str:
        if self.kind == "delegated":
            return f"grant:{self.grant_id}"
        return f"user:{self.user_id}" if self.is_user else f"partner:{self.partner_token_id}"


def _encode(claims: dict, ttl_seconds: int) -> tuple[str, int]:
    now = int(time.time())
    payload = {
        **claims,
        "iss": config.JWT_ISSUER,
        "aud": config.JWT_AUDIENCE,
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": claims.get("jti") or secrets.token_urlsafe(16),
    }
    return jwt.encode(payload, config.jwt_secret(), algorithm=config.JWT_ALGORITHM), payload["exp"]


def create_user_token(user_id: int, role: str, courier_id: int | None = None) -> tuple[str, int]:
    """Jeton de connexion. Contient le strict nécessaire pour autoriser sans relire la base.

    Jamais dedans : e-mail, téléphone, mot de passe ou empreinte. Le contenu d'un JWT est
    seulement encodé en base64, pas chiffré : n'importe qui peut le lire.
    """
    claims = {"sub": str(user_id), "typ": "user", "role": role}
    if courier_id is not None:
        claims["courier_id"] = courier_id
    return _encode(claims, config.JWT_TTL_SECONDS)


def create_partner_token(partner_token_id: int, restaurant_id: int, scope: str, jti: str) -> tuple[str, int]:
    claims = {
        "sub": f"partner:{partner_token_id}",
        "typ": "partner",
        "scope": scope,
        "restaurant_id": restaurant_id,
        "jti": jti,
    }
    return _encode(claims, config.PARTNER_TOKEN_TTL_SECONDS)


def create_delegated_token(user_id: int, grant_id: int, client_id: str, scope: str) -> tuple[str, int]:
    """Étape 12 : jeton remis à une appli tierce APRÈS l'accord du client.

    Il agit pour CE client (sub), au nom de CETTE appli (client_id), pour CE droit seulement (scope).
    Il n'a aucun rôle : il n'ouvre que les routes qui acceptent explicitement ce droit.
    """
    claims = {"sub": str(user_id), "typ": "delegated", "scope": scope, "grant_id": grant_id, "client_id": client_id}
    return _encode(claims, config.OAUTH_TOKEN_TTL_SECONDS)


def decode_token(token: str) -> dict:
    """VÉRIFIE le jeton puis renvoie son contenu. Toute anomalie lève TokenError (=> 401).

    - algorithms=["HS256"] : liste FERMÉE. Un jeton "alg": "none" (sans signature) ou signé avec un
      autre algorithme est refusé, au lieu de laisser le jeton choisir comment il sera vérifié.
    - la signature est recalculée avec NOTRE clé : un rôle modifié à la main, ou une autre clé,
      donne une signature qui ne correspond pas.
    - exp, iat, iss, aud, sub obligatoires.
    """
    try:
        return jwt.decode(
            token,
            config.jwt_secret(),
            algorithms=[config.JWT_ALGORITHM],
            audience=config.JWT_AUDIENCE,
            issuer=config.JWT_ISSUER,
            options={"require": ["exp", "iat", "iss", "aud", "sub", "typ", "jti"]},
        )
    except jwt.ExpiredSignatureError:
        raise TokenError("TOKEN_EXPIRED", "Le jeton a expiré : reconnectez-vous (POST /v1/auth/login).")
    except jwt.InvalidTokenError:
        raise TokenError("TOKEN_INVALID", "Jeton invalide.")


def principal_from_claims(claims: dict) -> Principal:
    """Transforme un contenu VÉRIFIÉ en Principal. Un contenu incohérent est refusé (401)."""
    try:
        if claims["typ"] == "user" and claims.get("role") in config.ROLES:
            courier_id = claims.get("courier_id")
            return Principal(
                kind="user",
                user_id=int(claims["sub"]),
                role=claims["role"],
                courier_id=int(courier_id) if courier_id is not None else None,
                jti=claims["jti"],
            )
        if claims["typ"] == "partner":
            return Principal(
                kind="partner",
                partner_token_id=int(str(claims["sub"]).removeprefix("partner:")),
                restaurant_id=int(claims["restaurant_id"]),
                scopes=frozenset(str(claims.get("scope", "")).split()),
                jti=claims["jti"],
            )
        if claims["typ"] == "delegated":
            return Principal(
                kind="delegated",
                user_id=int(claims["sub"]),
                scopes=frozenset(str(claims.get("scope", "")).split()),
                grant_id=int(claims["grant_id"]),
                client_id=str(claims["client_id"]),
                jti=claims["jti"],
            )
    except (KeyError, TypeError, ValueError):
        pass
    raise TokenError("TOKEN_INVALID", "Jeton invalide.")


def bearer_token(authorization: str | None) -> str | None:
    """Extrait le jeton de l'en-tête « Authorization: Bearer <jeton> »."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def try_principal(authorization: str | None) -> Principal | None:
    """Version silencieuse, pour le compteur de débit : None si pas de jeton valide."""
    token = bearer_token(authorization)
    if token is None:
        return None
    try:
        return principal_from_claims(decode_token(token))
    except TokenError:
        return None
