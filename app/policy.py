"""Bloc 2, étapes 2, 4, 5 et 10 : qui a le droit d'appeler quoi.

REFUS PAR DÉFAUT. `enforce_policy` est une dépendance GLOBALE de l'application (main.py) :
elle s'exécute avant CHAQUE route, avant même l'ouverture de la connexion à la base.

- Une route doit déclarer sa règle avec @public ou @allow(...). Sinon : 401 sans jeton,
  403 avec n'importe quel jeton, même admin. Oublier la règle ferme la route au lieu de l'ouvrir.
- @allow("client", "admin")            : utilisateurs connectés ayant l'un de ces rôles
- @allow("admin", scope="orders:read") : ... ou jeton partenaire portant ce droit
- @allow("client", delegated_scope="orders:read") : ... ou jeton délégué par un client à une appli (bonus)

La règle porte sur le RÔLE (« un client peut-il payer ? »). La question « est-ce SA commande ? »
se règle dans la requête SQL de la route (WHERE user_id = :id_du_jeton), voir orders.py.
"""
from dataclasses import dataclass

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import db
from .errors import ApiError
from .security import Principal, TokenError, decode_token, principal_from_claims

POLICY_ATTR = "__miamzy_policy__"

# auto_error=False : on fabrique nous-mêmes le 401, au format d'erreur de l'API.
# HTTPBearer sert aussi à afficher le bouton « Authorize » dans /docs.
_bearer = HTTPBearer(auto_error=False, description="Jeton obtenu avec POST /v1/auth/login")


@dataclass(frozen=True)
class Policy:
    public: bool = False
    roles: tuple[str, ...] = ()
    scope: str | None = None  # droit accepté d'un jeton partenaire (étape 10)
    delegated_scope: str | None = None  # droit accepté d'un jeton délégué par un client (étape 12)


def public(endpoint):
    """Route ouverte sans jeton (connexion, inscription). À utiliser avec parcimonie."""
    setattr(endpoint, POLICY_ATTR, Policy(public=True))
    return endpoint


def allow(*roles: str, scope: str | None = None, delegated_scope: str | None = None):
    def decorator(endpoint):
        setattr(endpoint, POLICY_ATTR, Policy(roles=roles, scope=scope, delegated_scope=delegated_scope))
        return endpoint

    return decorator


def unauthorized(code: str, message: str) -> ApiError:
    return ApiError(401, code, message, headers={"WWW-Authenticate": "Bearer"})


def forbidden(message: str = "Vous n'avez pas le droit d'effectuer cette action.") -> ApiError:
    return ApiError(403, "FORBIDDEN", message)


def _check_partner_token_active(principal: Principal) -> None:
    """Étape 10 : un jeton partenaire est révocable. On vérifie en base qu'il n'est pas révoqué."""
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT revoked_at FROM partner_tokens WHERE id = ? AND jti = ?",
            (principal.partner_token_id, principal.jti),
        ).fetchone()
    finally:
        conn.close()
    if row is None or row["revoked_at"] is not None:
        raise unauthorized("TOKEN_REVOKED", "Ce jeton partenaire a été révoqué.")


def _check_grant_active(principal: Principal) -> None:
    """Étape 12 : le client peut retirer son accord à tout moment. On vérifie en base qu'il tient toujours."""
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT revoked_at FROM oauth_grants WHERE id = ? AND user_id = ? AND client_id = ?",
            (principal.grant_id, principal.user_id, principal.client_id),
        ).fetchone()
    finally:
        conn.close()
    if row is None or row["revoked_at"] is not None:
        raise unauthorized("TOKEN_REVOKED", "Le client a retiré son autorisation à cette application.")


def enforce_policy(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Principal | None:
    endpoint = request.scope.get("endpoint")
    policy: Policy | None = getattr(endpoint, POLICY_ATTR, None)
    if policy is not None and policy.public:
        return None

    # 1. Authentification : qui es-tu ? (401)
    if credentials is None:
        raise unauthorized(
            "AUTH_REQUIRED",
            "Authentification requise : envoyez l'en-tête « Authorization: Bearer <jeton> » "
            "(jeton obtenu avec POST /v1/auth/login).",
        )
    try:
        principal = principal_from_claims(decode_token(credentials.credentials))
    except TokenError as exc:
        raise unauthorized(exc.code, exc.message)
    if principal.kind == "partner":
        _check_partner_token_active(principal)
    elif principal.kind == "delegated":
        _check_grant_active(principal)

    # 2. Autorisation : as-tu le droit ? (403)
    if policy is None:
        # Route oubliée : fermée pour tout le monde.
        raise forbidden("Aucune règle d'accès n'est définie pour cette route : accès refusé par défaut.")
    if principal.is_user and principal.role in policy.roles:
        request.state.principal = principal
        return principal
    if principal.kind == "partner" and policy.scope is not None and policy.scope in principal.scopes:
        request.state.principal = principal
        return principal
    if (principal.kind == "delegated" and policy.delegated_scope is not None
            and policy.delegated_scope in principal.scopes):
        request.state.principal = principal
        return principal
    raise forbidden()


def current_principal(principal: Principal | None = Depends(enforce_policy)) -> Principal:
    """À utiliser dans les routes protégées. Même objet que celui vérifié par enforce_policy (cache FastAPI)."""
    assert principal is not None, "current_principal utilisé sur une route publique"
    return principal
