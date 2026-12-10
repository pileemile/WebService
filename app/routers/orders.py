"""Commandes et paiements : besoins 1 (lister), 2 (consulter), 3 (créer), 4 (payer)."""
import hashlib
import sqlite3

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.responses import JSONResponse

from .. import config
from ..db import get_db, immediate_transaction, utc_now_iso
from ..errors import ApiError
from ..schemas import (
    ErrorResponse,
    OrderCreate,
    OrderDetail,
    OrderPage,
    PaymentCreate,
    PaymentOut,
)

router = APIRouter(tags=["orders"])

ERRORS = {
    400: {"model": ErrorResponse, "description": "Requête mal formée (JSON illisible, en-tête manquant)"},
    404: {"model": ErrorResponse, "description": "Ressource introuvable"},
    409: {"model": ErrorResponse, "description": "Conflit avec l'état de la ressource"},
    422: {"model": ErrorResponse, "description": "Données invalides"},
    429: {"model": ErrorResponse, "description": "Trop de requêtes (voir Retry-After)"},
}

ORDER_COLUMNS = (
    "id, restaurant_id, user_id, status, subtotal_cents, discount_cents, total_cents, promo_code, created_at"
)


def _order_summary(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "restaurant_id": row["restaurant_id"],
        "user_id": row["user_id"],
        "status": row["status"],
        "total_cents": row["total_cents"],
        "currency": config.CURRENCY,
        "created_at": row["created_at"],
        "subtotal_cents": row["subtotal_cents"],
        "discount_cents": row["discount_cents"],
        "promo_code": row["promo_code"],
    }


def _fetch_order_detail(db: sqlite3.Connection, order_id: int) -> dict | None:
    row = db.execute(f"SELECT {ORDER_COLUMNS} FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        return None
    items = db.execute(
        "SELECT menu_item_id, name, unit_price_cents, quantity FROM order_items WHERE order_id = ? ORDER BY id",
        (order_id,),
    ).fetchall()
    order = _order_summary(row)
    order["items"] = [
        {
            "menu_item_id": it["menu_item_id"],
            "name": it["name"],
            "unit_price_cents": it["unit_price_cents"],
            "quantity": it["quantity"],
            "line_total_cents": it["unit_price_cents"] * it["quantity"],
        }
        for it in items
    ]
    return order


def _order_not_found(order_id: int) -> ApiError:
    return ApiError(404, "ORDER_NOT_FOUND", f"Aucune commande avec l'id {order_id}.")


# ---------------------------------------------------------------- 1. Lister (étape 3)
@router.get("/orders", response_model=OrderPage, responses={k: ERRORS[k] for k in (422, 429)})
def list_orders(
    limit: int = Query(
        config.PAGE_DEFAULT,
        ge=1,
        description=f"Taille de page. Défaut {config.PAGE_DEFAULT}, plafonnée à {config.PAGE_MAX}.",
    ),
    cursor: int | None = Query(
        None, ge=1, description="Valeur `pagination.next_cursor` de la page précédente (à renvoyer telle quelle)."
    ),
    db: sqlite3.Connection = Depends(get_db),
):
    limit = min(limit, config.PAGE_MAX)  # 100 000 demandés -> 100 renvoyés, jamais plus
    # Pagination par curseur (keyset) : la base descend dans l'index de la clé primaire et ne lit
    # que limit+1 lignes, quelle que soit la page (OFFSET, lui, relirait toutes les lignes sautées).
    # +1 ligne : seulement pour savoir s'il existe une page suivante.
    if cursor is None:
        rows = db.execute(
            f"SELECT {ORDER_COLUMNS} FROM orders ORDER BY id DESC LIMIT ?", (limit + 1,)
        ).fetchall()
    else:
        rows = db.execute(
            f"SELECT {ORDER_COLUMNS} FROM orders WHERE id < ? ORDER BY id DESC LIMIT ?",
            (cursor, limit + 1),
        ).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    return {
        "data": [_order_summary(r) for r in rows],
        "pagination": {
            "limit": limit,
            "next_cursor": rows[-1]["id"] if has_more else None,
            "has_more": has_more,
        },
    }


# ---------------------------------------------------------------- 2. Consulter
@router.get("/orders/{order_id}", response_model=OrderDetail, responses={k: ERRORS[k] for k in (404, 429)})
def get_order(order_id: int, db: sqlite3.Connection = Depends(get_db)):
    order = _fetch_order_detail(db, order_id)
    if order is None:
        raise _order_not_found(order_id)
    return order


# ---------------------------------------------------------------- 3. Créer (+ code promo, étape 7)
@router.post(
    "/restaurants/{restaurant_id}/orders",
    status_code=201,
    response_model=OrderDetail,
    responses={k: ERRORS[k] for k in (400, 404, 422, 429)},
)
def create_order(
    restaurant_id: int,
    body: OrderCreate,
    response: Response,
    db: sqlite3.Connection = Depends(get_db),
):
    if not body.items:
        raise ApiError(
            422,
            "EMPTY_CART",
            "Le panier est vide : ajoutez au moins un article dans 'items', "
            'ex. [{"menu_item_id": 1, "quantity": 2}].',
            [{"field": "body.items", "message": "doit contenir au moins 1 article"}],
        )

    # Un même article envoyé deux fois -> quantités additionnées.
    quantities: dict[int, int] = {}
    for item in body.items:
        quantities[item.menu_item_id] = quantities.get(item.menu_item_id, 0) + item.quantity

    with immediate_transaction(db):
        if db.execute("SELECT 1 FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone() is None:
            raise ApiError(404, "RESTAURANT_NOT_FOUND", f"Aucun restaurant avec l'id {restaurant_id}.")
        if db.execute("SELECT 1 FROM users WHERE id = ?", (body.user_id,)).fetchone() is None:
            raise ApiError(
                422,
                "USER_NOT_FOUND",
                f"L'utilisateur {body.user_id} n'existe pas.",
                [{"field": "body.user_id", "message": "utilisateur inconnu"}],
            )

        ids = list(quantities)
        placeholders = ",".join("?" * len(ids))
        # Le prix vient TOUJOURS de la base, jamais du client.
        menu = {
            r["id"]: r
            for r in db.execute(
                f"SELECT id, name, price_cents FROM menu_items WHERE restaurant_id = ? AND id IN ({placeholders})",
                (restaurant_id, *ids),
            )
        }
        unknown = [i for i in ids if i not in menu]
        if unknown:
            raise ApiError(
                422,
                "MENU_ITEM_NOT_FOUND",
                f"Ces articles n'existent pas dans le menu du restaurant {restaurant_id} : {unknown}.",
                [{"field": "body.items", "message": f"menu_item_id {i} inconnu pour ce restaurant"} for i in unknown],
            )

        subtotal = sum(menu[i]["price_cents"] * q for i, q in quantities.items())

        promo_code, discount = None, 0
        if body.promo_code is not None:
            code = body.promo_code.strip().upper()
            promo = db.execute(
                "SELECT code, percent_off FROM promo_codes WHERE code = ? AND active = 1", (code,)
            ).fetchone()
            if promo is None:
                raise ApiError(
                    422,
                    "INVALID_PROMO_CODE",
                    f"Le code promo '{body.promo_code}' n'existe pas ou n'est plus actif. "
                    "Retirez-le pour commander sans réduction.",
                    [{"field": "body.promo_code", "message": "code inconnu ou expiré"}],
                )
            promo_code = promo["code"]
            discount = subtotal * promo["percent_off"] // 100  # réduction arrondie au centime inférieur

        cur = db.execute(
            "INSERT INTO orders (user_id, restaurant_id, status, subtotal_cents, discount_cents, total_cents, "
            "promo_code, created_at) VALUES (?, ?, 'pending', ?, ?, ?, ?, ?)",
            (body.user_id, restaurant_id, subtotal, discount, subtotal - discount, promo_code, utc_now_iso()),
        )
        order_id = cur.lastrowid
        db.executemany(
            "INSERT INTO order_items (order_id, menu_item_id, name, unit_price_cents, quantity) VALUES (?, ?, ?, ?, ?)",
            [(order_id, i, menu[i]["name"], menu[i]["price_cents"], q) for i, q in quantities.items()],
        )

    response.headers["Location"] = f"/v1/orders/{order_id}"
    return _fetch_order_detail(db, order_id)


# ---------------------------------------------------------------- 4. Payer (étape 4 : idempotence)
def _payment_out(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "order_id": row["order_id"],
        "amount_cents": row["amount_cents"],
        "currency": row["currency"],
        "method": row["method"],
        "status": row["status"],
        "created_at": row["created_at"],
    }


PAYMENT_COLUMNS = "id, order_id, amount_cents, currency, method, status, request_fingerprint, created_at"


@router.post(
    "/orders/{order_id}/payments",
    status_code=201,
    response_model=PaymentOut,
    responses={k: ERRORS[k] for k in (400, 404, 409, 422, 429)},
)
def create_payment(
    order_id: int,
    body: PaymentCreate,
    idempotency_key: str | None = Header(
        None,
        alias="Idempotency-Key",
        description="Identifiant unique de la TENTATIVE de paiement, généré par le client (UUID v4). "
        "Le renvoyer à l'identique en cas de nouvel essai.",
    ),
    db: sqlite3.Connection = Depends(get_db),
):
    if idempotency_key is None or not idempotency_key.strip():
        raise ApiError(
            400,
            "IDEMPOTENCY_KEY_MISSING",
            "L'en-tête 'Idempotency-Key' est obligatoire pour payer. Générez un UUID v4 côté client "
            "et renvoyez le même en cas de nouvel essai : vous ne serez jamais débité deux fois.",
            [{"field": "header.Idempotency-Key", "message": "obligatoire"}],
        )
    key = idempotency_key.strip()
    if len(key) > 255:
        raise ApiError(
            400,
            "IDEMPOTENCY_KEY_INVALID",
            "L'en-tête 'Idempotency-Key' ne doit pas dépasser 255 caractères.",
            [{"field": "header.Idempotency-Key", "message": "255 caractères maximum"}],
        )
    # Empreinte de la requête : sert à détecter une même clé réutilisée pour une AUTRE requête.
    fingerprint = hashlib.sha256(f"{order_id}|{body.method}".encode()).hexdigest()

    with immediate_transaction(db):
        existing = db.execute(
            f"SELECT {PAYMENT_COLUMNS} FROM payments WHERE idempotency_key = ?", (key,)
        ).fetchone()
        if existing is not None:
            if existing["request_fingerprint"] != fingerprint:
                raise ApiError(
                    422,
                    "IDEMPOTENCY_KEY_REUSED",
                    "Cette Idempotency-Key a déjà servi pour une requête différente "
                    "(autre commande ou autre moyen de paiement). Générez une nouvelle clé.",
                    [{"field": "header.Idempotency-Key", "message": "déjà utilisée pour une autre requête"}],
                )
            # Rejeu : on renvoie EXACTEMENT la même réponse que la première fois, sans rien recréer.
            return JSONResponse(
                status_code=201,
                content=_payment_out(existing),
            )

        order = db.execute("SELECT id, status, total_cents FROM orders WHERE id = ?", (order_id,)).fetchone()
        if order is None:
            raise _order_not_found(order_id)
        if order["status"] == "paid":
            raise ApiError(409, "ORDER_ALREADY_PAID", f"La commande {order_id} est déjà payée.")

        cur = db.execute(
            "INSERT INTO payments (order_id, amount_cents, currency, method, status, idempotency_key, "
            "request_fingerprint, created_at) VALUES (?, ?, ?, ?, 'succeeded', ?, ?, ?)",
            (order_id, order["total_cents"], config.CURRENCY, body.method, key, fingerprint, utc_now_iso()),
        )
        db.execute("UPDATE orders SET status = 'paid' WHERE id = ?", (order_id,))
        payment = db.execute(f"SELECT {PAYMENT_COLUMNS} FROM payments WHERE id = ?", (cur.lastrowid,)).fetchone()

    return JSONResponse(status_code=201, content=_payment_out(payment))
