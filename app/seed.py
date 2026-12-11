"""Remplit la base : 20 restaurants, 5 000 commandes, 50 utilisateurs, 10 livreurs, codes promo.

Usage : python -m app.seed            (recrée miamzy.db à partir de zéro)
Données déterministes (graine fixe) : tout le monde dans le groupe a la même base.

Bloc 2 : quatre comptes de démo, utilisables pour se connecter (voir DEMO_ACCOUNTS).
Leur mot de passe est lu dans MIAMZY_DEMO_PASSWORD (.env) : il n'est jamais écrit dans le code.
Les 46 autres utilisateurs sont des clients SANS mot de passe utilisable (empreinte « ! »,
comme dans /etc/shadow) : personne ne peut se connecter à leur place.
"""
import hashlib
import os
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, db, security

RESTAURANTS = [
    ("Chez Lulu", "Paris"), ("Le Petit Wok", "Paris"), ("Pizza Nostra", "Lyon"), ("Sushi Kaze", "Lyon"),
    ("Burger Factory", "Lille"), ("Taj Mahal", "Lille"), ("La Crêperie", "Rennes"), ("Taco Loco", "Nantes"),
    ("Le Bouchon", "Lyon"), ("Pho Saigon", "Paris"), ("Kebab Express", "Marseille"), ("Green Bowl", "Bordeaux"),
    ("Pasta Mia", "Nice"), ("Le Grill", "Toulouse"), ("Bao Bao", "Paris"), ("Couscous Royal", "Marseille"),
    ("Poke Hana", "Bordeaux"), ("La Tartine", "Strasbourg"), ("Ramen Ya", "Toulouse"), ("Falafel & Co", "Nantes"),
]
DISHES = [
    "Plat du jour", "Burger classique", "Pizza margherita", "Salade César", "Pad thaï", "Ramen shoyu",
    "Curry végétarien", "Tacos poulet", "Bowl saumon", "Lasagnes", "Frites maison", "Tiramisu",
    "Cookie", "Limonade", "Thé glacé", "Eau pétillante",
]
FIRST_NAMES = ["Alice", "Bilal", "Chloé", "David", "Emma", "Farid", "Gaëlle", "Hugo", "Inès", "Jules",
               "Karim", "Léa", "Malo", "Nora", "Oscar", "Paul", "Quentin", "Rose", "Sami", "Théo"]
LAST_NAMES = ["Martin", "Bernard", "Dubois", "Durand", "Leroy", "Moreau", "Simon", "Laurent", "Michel", "Garcia"]


# (id, nom affiché, e-mail, rôle, id de la fiche livreur)
DEMO_ACCOUNTS = [
    (1, "Alice M.", "alice@miamzy.test", "client", None),
    (2, "Bilal B.", "bilal@miamzy.test", "client", None),
    (3, "Chloé (livreuse)", "chloe@miamzy.test", "courier", 1),
    (4, "Admin Miamzy", "admin@miamzy.test", "admin", None),
]
CLIENT_IDS_DEMO = [1, 2]
UNUSABLE_PASSWORD = "!"  # pas une empreinte Argon2 valide : toute vérification échoue


def payment_fingerprint(user_id: int, order_id: int, method: str) -> str:
    """Empreinte d'une requête de paiement (étape 4 du TP 1). Bloc 2 : inclut l'utilisateur."""
    return hashlib.sha256(f"{user_id}|{order_id}|{method}".encode()).hexdigest()


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def seed(
    db_path: str,
    n_restaurants: int = 20,
    n_users: int = 50,
    n_orders: int = 5000,
    n_couriers: int = 10,
    demo_password: str | None = None,
    rng_seed: int = 42,
) -> None:
    if not demo_password or len(demo_password) < config.PASSWORD_MIN_LENGTH:
        raise ValueError(
            f"Mot de passe des comptes de démo absent ou trop court ({config.PASSWORD_MIN_LENGTH} caractères "
            "minimum) : renseignez MIAMZY_DEMO_PASSWORD dans .env (voir .env.example)."
        )
    rng = random.Random(rng_seed)
    for suffix in ("", "-wal", "-shm"):
        Path(db_path + suffix).unlink(missing_ok=True)

    conn = db.connect(db_path)
    db.init_schema(conn)
    start = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)

    with db.immediate_transaction(conn):
        conn.executemany(
            "INSERT INTO restaurants (id, name, city) VALUES (?, ?, ?)",
            [(i + 1, *RESTAURANTS[i % len(RESTAURANTS)]) for i in range(n_restaurants)],
        )
        menu: dict[int, list[tuple[int, str, int]]] = {}
        menu_rows = []
        item_id = 1
        for r in range(1, n_restaurants + 1):
            menu[r] = []
            for dish in rng.sample(DISHES, 8):
                price = rng.randrange(250, 2200, 10)
                menu[r].append((item_id, dish, price))
                menu_rows.append((item_id, r, dish, price))
                item_id += 1
        conn.executemany(
            "INSERT INTO menu_items (id, restaurant_id, name, price_cents) VALUES (?, ?, ?, ?)", menu_rows
        )

        conn.execute(
            "INSERT INTO oauth_clients (client_id, name, redirect_uri) VALUES (?, ?, ?)",
            (config.OAUTH_DEMO_CLIENT_ID, config.OAUTH_DEMO_CLIENT_NAME, config.OAUTH_DEMO_REDIRECT_URI),
        )
        conn.executemany(
            "INSERT INTO couriers (id, display_name) VALUES (?, ?)",
            [(c, f"Livreur {c}") for c in range(1, n_couriers + 1)],
        )

        def phone() -> str:
            return f"+33 6 {rng.randrange(10, 99)} {rng.randrange(10, 99)} {rng.randrange(10, 99)} {rng.randrange(10, 99)}"

        users = []
        for uid, name, email, role, courier_id in DEMO_ACCOUNTS:
            # Une empreinte par compte : Argon2 tire un sel différent à chaque appel.
            users.append((uid, name, email, phone(), security.hash_password(demo_password), role, courier_id,
                          _iso(start - timedelta(days=rng.randrange(1, 700)))))
        for u in range(len(DEMO_ACCOUNTS) + 1, n_users + 1):
            first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
            users.append((
                u,
                f"{first} {last[0]}.",
                f"{first.lower()}.{last.lower()}{u}@example.com",
                phone(),
                UNUSABLE_PASSWORD,
                "client",
                None,
                _iso(start - timedelta(days=rng.randrange(1, 700))),
            ))
        conn.executemany(
            "INSERT INTO users (id, display_name, email, phone, password_hash, role, courier_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            users,
        )
        client_ids = CLIENT_IDS_DEMO + list(range(len(DEMO_ACCOUNTS) + 1, n_users + 1))

        conn.executemany(
            "INSERT INTO promo_codes (code, percent_off, active) VALUES (?, ?, ?)",
            [("BIENVENUE10", 10, 1), ("MIAMZY20", 20, 1), ("NOEL2025", 30, 0)],
        )

        orders, items, payments = [], [], []
        when = start
        for o in range(1, n_orders + 1):
            when += timedelta(minutes=rng.randrange(1, 90))
            r = rng.randrange(1, n_restaurants + 1)
            chosen = rng.sample(menu[r], rng.randrange(1, 5))
            subtotal = 0
            for mid, name, price in chosen:
                qty = rng.randrange(1, 4)
                subtotal += price * qty
                items.append((o, mid, name, price, qty))
            user_id = rng.choice(client_ids)
            paid = rng.random() < 0.8
            # Une commande payée est confiée à un livreur ; environ 60 % sont déjà livrées.
            courier_id = rng.randrange(1, n_couriers + 1) if paid else None
            delivered = paid and rng.random() < 0.6
            status = "delivered" if delivered else ("paid" if paid else "pending")
            orders.append((o, user_id, r, status, subtotal, 0, subtotal, None, courier_id, _iso(when),
                           _iso(when + timedelta(minutes=40)) if delivered else None))
            if paid:
                key = str(uuid.UUID(int=rng.getrandbits(128), version=4))
                payments.append((o, subtotal, config.CURRENCY, "card", "succeeded", key,
                                 payment_fingerprint(user_id, o, "card"), _iso(when + timedelta(minutes=1))))
        conn.executemany(
            "INSERT INTO orders (id, user_id, restaurant_id, status, subtotal_cents, discount_cents, total_cents, "
            "promo_code, courier_id, created_at, delivered_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            orders,
        )
        conn.executemany(
            "INSERT INTO order_items (order_id, menu_item_id, name, unit_price_cents, quantity) VALUES (?, ?, ?, ?, ?)",
            items,
        )
        conn.executemany(
            "INSERT INTO payments (order_id, amount_cents, currency, method, status, idempotency_key, "
            "request_fingerprint, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            payments,
        )
    conn.close()


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MIAMZY_DB", config.DB_PATH)
    seed(path, demo_password=config.demo_password())
    print(f"Base créée : {path} (20 restaurants, 50 utilisateurs, 5000 commandes, 10 livreurs)")
    print("Comptes de démo (mot de passe : MIAMZY_DEMO_PASSWORD du fichier .env) :")
    for _, name, email, role, _ in DEMO_ACCOUNTS:
        print(f"  {role:8} {email}  ({name})")
