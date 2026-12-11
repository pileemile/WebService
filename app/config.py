"""Réglages de l'API. Tout est ici pour pouvoir le justifier dans DECISIONS.md.

Bloc 2, étape 9 : AUCUN secret n'est écrit dans ce fichier. Les secrets sont lus dans les
variables d'environnement, elles-mêmes remplies par le fichier .env (ignoré par Git).
Modèle sans valeurs : .env.example.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Charge .env s'il existe. Une variable déjà définie dans l'environnement (Docker, CI) est prioritaire.
load_dotenv(BASE_DIR / ".env", override=False)

# Base SQLite (fichier). Surchargeable par variable d'environnement (les tests utilisent une base temporaire).
# SQLite n'a ni serveur ni mot de passe : l'accès à la base = l'accès au fichier (droits du système).
DB_PATH = os.environ.get("MIAMZY_DB", str(BASE_DIR / "miamzy.db"))

# MIAMZY_SQL_LOG=1 affiche chaque requête SQL envoyée à la base (preuve de l'étape 3).
SQL_LOG = os.environ.get("MIAMZY_SQL_LOG") == "1"

# Étape 3 : pagination
PAGE_DEFAULT = 20
PAGE_MAX = 100

# Étape 6 : limitation de débit (par client, fenêtre fixe)
RATE_LIMIT_REQUESTS = 100
RATE_LIMIT_WINDOW_SECONDS = 60

# Étape 9 (bonus) : un livreur envoie normalement 1 position / 5 s.
# On tolère 2 positions par seconde (rattrapage réseau), au-delà -> 429.
COURIER_LIMIT_REQUESTS = 2
COURIER_LIMIT_WINDOW_SECONDS = 1

CURRENCY = "EUR"

# ------------------------------------------------------------------ Bloc 2 : sécurité
ROLES = ("client", "courier", "admin")

# Étape 2 : jeton de connexion. HS256 = HMAC-SHA256, une seule clé secrète, connue de la seule API.
JWT_ALGORITHM = "HS256"
JWT_ISSUER = "miamzy-api"
JWT_AUDIENCE = "miamzy"
JWT_SECRET_MIN_LENGTH = 32
# Durée de vie du jeton utilisateur : 15 min AU PLUS. Configurable vers le bas pour tester l'expiration.
JWT_TTL_MAX_SECONDS = 15 * 60
JWT_TTL_SECONDS = min(int(os.environ.get("MIAMZY_JWT_TTL_SECONDS", JWT_TTL_MAX_SECONDS)), JWT_TTL_MAX_SECONDS)

# Étape 10 : jeton partenaire (machine à machine). Plus long, mais révocable en base.
PARTNER_TOKEN_TTL_SECONDS = 30 * 24 * 3600

# Étape 12 (bonus) : écran d'autorisation (OAuth 2, code d'autorisation + PKCE).
OAUTH_CODE_TTL_SECONDS = 60          # le code ne sert qu'à être échangé, tout de suite, une seule fois
OAUTH_TOKEN_TTL_SECONDS = 60 * 60    # jeton délégué : 1 h, révocable à tout moment par le client
OAUTH_SCOPES = {"orders:read": "lire vos commandes"}
# Appli partenaire de démo (scripts/appli_partenaire.py). Ce n'est pas un secret : PKCE n'en demande pas.
OAUTH_DEMO_CLIENT_ID = "budget-repas"
OAUTH_DEMO_CLIENT_NAME = "Budget Repas"
OAUTH_DEMO_REDIRECT_URI = os.environ.get("MIAMZY_OAUTH_DEMO_REDIRECT_URI", "http://127.0.0.1:8001/callback")

# Étape 6 : une connexion qu'on ne peut pas forcer.
LOGIN_MAX_FAILURES_PER_ACCOUNT = 5
LOGIN_MAX_FAILURES_PER_IP = 20
LOGIN_FAILURE_WINDOW_SECONDS = 15 * 60
LOGIN_BLOCK_SECONDS = 15 * 60

# Étape 1 : longueur minimale d'un mot de passe à l'inscription.
PASSWORD_MIN_LENGTH = 12


def jwt_secret() -> str:
    """La clé de signature, lue à chaque appel (les tests peuvent la changer avec monkeypatch.setenv).

    L'API refuse de démarrer sans clé, ou avec une clé trop courte (voir main.lifespan).
    """
    secret = os.environ.get("MIAMZY_JWT_SECRET", "")
    if len(secret) < JWT_SECRET_MIN_LENGTH:
        raise RuntimeError(
            "MIAMZY_JWT_SECRET absente ou trop courte (32 caractères minimum). "
            "Copiez .env.example en .env puis générez une clé : "
            "python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
    return secret


def demo_password() -> str | None:
    """Mot de passe des comptes de démo créés par le seed (jamais écrit dans le code)."""
    return os.environ.get("MIAMZY_DEMO_PASSWORD") or None
