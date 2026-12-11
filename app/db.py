"""Accès SQLite (module standard sqlite3, sans ORM : chaque requête SQL est visible et explicable)."""
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

logger = logging.getLogger("miamzy.sql")

SCHEMA = """
CREATE TABLE IF NOT EXISTS restaurants (
    id    INTEGER PRIMARY KEY,
    name  TEXT NOT NULL,
    city  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS menu_items (
    id             INTEGER PRIMARY KEY,
    restaurant_id  INTEGER NOT NULL REFERENCES restaurants(id),
    name           TEXT NOT NULL,
    price_cents    INTEGER NOT NULL CHECK (price_cents >= 0)
);
CREATE INDEX IF NOT EXISTS idx_menu_items_restaurant ON menu_items(restaurant_id);

CREATE TABLE IF NOT EXISTS couriers (
    id            INTEGER PRIMARY KEY,
    display_name  TEXT NOT NULL
);

-- Données sensibles : email, phone, password_hash ne sortent JAMAIS de l'API.
-- Bloc 2 : password_hash = empreinte Argon2id (jamais le mot de passe), role, et pour un livreur
-- le lien vers sa fiche livreur (courier_id).
CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY,
    display_name   TEXT NOT NULL,
    email          TEXT NOT NULL UNIQUE,
    phone          TEXT,
    password_hash  TEXT NOT NULL,
    role           TEXT NOT NULL DEFAULT 'client' CHECK (role IN ('client', 'courier', 'admin')),
    courier_id     INTEGER UNIQUE REFERENCES couriers(id),
    created_at     TEXT NOT NULL,
    CHECK ((role = 'courier') = (courier_id IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS promo_codes (
    code         TEXT PRIMARY KEY,
    percent_off  INTEGER NOT NULL CHECK (percent_off BETWEEN 1 AND 100),
    active       INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    restaurant_id   INTEGER NOT NULL REFERENCES restaurants(id),
    status          TEXT NOT NULL CHECK (status IN ('pending', 'paid', 'delivered')),
    subtotal_cents  INTEGER NOT NULL,
    discount_cents  INTEGER NOT NULL DEFAULT 0,
    total_cents     INTEGER NOT NULL,
    promo_code      TEXT REFERENCES promo_codes(code),
    courier_id      INTEGER REFERENCES couriers(id),  -- bloc 2 : livreur chargé de la commande
    created_at      TEXT NOT NULL,
    delivered_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, id);
CREATE INDEX IF NOT EXISTS idx_orders_courier ON orders(courier_id, id);
CREATE INDEX IF NOT EXISTS idx_orders_restaurant ON orders(restaurant_id, id);

CREATE TABLE IF NOT EXISTS order_items (
    id                INTEGER PRIMARY KEY,
    order_id          INTEGER NOT NULL REFERENCES orders(id),
    menu_item_id      INTEGER NOT NULL REFERENCES menu_items(id),
    name              TEXT NOT NULL,
    unit_price_cents  INTEGER NOT NULL,
    quantity          INTEGER NOT NULL CHECK (quantity > 0)
);
CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items(order_id);

-- La contrainte UNIQUE sur idempotency_key est le dernier rempart contre le double paiement :
-- même si deux requêtes passaient en même temps, la base refuserait la deuxième ligne.
CREATE TABLE IF NOT EXISTS payments (
    id                   INTEGER PRIMARY KEY,
    order_id             INTEGER NOT NULL REFERENCES orders(id),
    amount_cents         INTEGER NOT NULL,
    currency             TEXT NOT NULL,
    method               TEXT NOT NULL,
    status               TEXT NOT NULL,
    idempotency_key      TEXT NOT NULL UNIQUE,
    request_fingerprint  TEXT NOT NULL,
    created_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payments_order ON payments(order_id);

-- Bonus : on ne garde que la DERNIÈRE position de chaque livreur (une ligne par livreur).
CREATE TABLE IF NOT EXISTS courier_positions (
    courier_id   INTEGER PRIMARY KEY REFERENCES couriers(id),
    lat          REAL NOT NULL,
    lng          REAL NOT NULL,
    recorded_at  TEXT NOT NULL
);

-- Bloc 2, étape 10 : jetons partenaires. On ne stocke PAS le jeton, seulement son identifiant
-- unique (jti) : la table sert à révoquer un partenaire sans toucher aux autres.
CREATE TABLE IF NOT EXISTS partner_tokens (
    id             INTEGER PRIMARY KEY,
    partner_name   TEXT NOT NULL,
    restaurant_id  INTEGER NOT NULL REFERENCES restaurants(id),
    scope          TEXT NOT NULL,
    jti            TEXT NOT NULL UNIQUE,
    created_at     TEXT NOT NULL,
    expires_at     TEXT NOT NULL,
    revoked_at     TEXT
);

-- Bloc 2, étape 12 (bonus) : écran d'autorisation (OAuth 2).
-- Une appli partenaire enregistrée, avec l'UNIQUE adresse de retour acceptée (pas de redirection ouverte).
CREATE TABLE IF NOT EXISTS oauth_clients (
    client_id     TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    redirect_uri  TEXT NOT NULL
);

-- L'accord donné par UN client à UNE appli. Le révoquer invalide tous les jetons qui en sont issus.
CREATE TABLE IF NOT EXISTS oauth_grants (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    client_id   TEXT NOT NULL REFERENCES oauth_clients(client_id),
    scope       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    revoked_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_oauth_grants_user ON oauth_grants(user_id);

-- Codes d'autorisation : à usage unique, 60 s. On ne stocke que leur empreinte SHA-256.
CREATE TABLE IF NOT EXISTS oauth_codes (
    code_hash       TEXT PRIMARY KEY,
    grant_id        INTEGER NOT NULL REFERENCES oauth_grants(id),
    redirect_uri    TEXT NOT NULL,
    code_challenge  TEXT NOT NULL,
    expires_at      INTEGER NOT NULL,
    used_at         INTEGER
);
"""


def utc_now_iso() -> str:
    """Toutes les dates de l'API : ISO 8601, UTC, à la seconde. Ex : 2026-11-20T10:15:00Z"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_from_timestamp(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(db_path: str | None = None) -> sqlite3.Connection:
    # isolation_level=None : on gère les transactions nous-mêmes (BEGIN IMMEDIATE ... COMMIT).
    # check_same_thread=False : FastAPI peut ouvrir la connexion et l'utiliser dans deux threads différents.
    conn = sqlite3.connect(
        db_path or config.DB_PATH, isolation_level=None, check_same_thread=False, timeout=5
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if config.SQL_LOG:
        conn.set_trace_callback(lambda sql: logger.warning("SQL> %s", " ".join(sql.split())))
    return conn


def get_db():
    """Dépendance FastAPI : une connexion par requête, toujours refermée."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def init_schema(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)


@contextmanager
def immediate_transaction(conn: sqlite3.Connection):
    """Transaction qui prend le verrou d'écriture dès le début.

    Deux requêtes concurrentes sur la même ressource sont donc traitées l'une APRÈS l'autre :
    la seconde voit forcément ce que la première a écrit (indispensable pour l'idempotence).
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
