"""Formes des entrées / sorties (le contrat, en code). Prix en centimes d'euro (entiers), dates ISO 8601 UTC."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# ---------- Erreurs (étape 2) ----------
class ErrorDetail(BaseModel):
    field: str
    message: str


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail]


class ErrorResponse(BaseModel):
    error: ErrorBody


# ---------- Commandes ----------
class OrderItemIn(BaseModel):
    # extra="forbid" : un champ mal nommé côté front ("qty" au lieu de "quantity") est refusé
    # au lieu d'être ignoré en silence.
    model_config = ConfigDict(extra="forbid")

    menu_item_id: int = Field(gt=0, examples=[1])
    quantity: int = Field(ge=1, le=50, examples=[2])


class OrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: int = Field(gt=0, examples=[1])
    items: list[OrderItemIn] = Field(max_length=50)
    # v1.1 (étape 7) : champ OPTIONNEL -> les anciennes applis qui ne l'envoient pas fonctionnent comme avant.
    promo_code: str | None = Field(default=None, min_length=1, max_length=32, examples=["BIENVENUE10"])


class OrderItemOut(BaseModel):
    menu_item_id: int
    name: str
    unit_price_cents: int
    quantity: int
    line_total_cents: int


class OrderSummary(BaseModel):
    # --- champs v1.0 (ne jamais renommer / supprimer) ---
    id: int
    restaurant_id: int
    user_id: int  # uniquement l'id : jamais l'utilisateur complet (étape 5)
    status: Literal["pending", "paid"]
    total_cents: int
    currency: str
    created_at: str
    # --- champs ajoutés en v1.1 (étape 7) : ajout = non cassant ---
    subtotal_cents: int
    discount_cents: int
    promo_code: str | None


class OrderDetail(OrderSummary):
    items: list[OrderItemOut]


class Pagination(BaseModel):
    limit: int
    next_cursor: int | None
    has_more: bool


class OrderPage(BaseModel):
    data: list[OrderSummary]
    pagination: Pagination


# ---------- Paiements (étape 4) ----------
class PaymentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: Literal["card", "paypal"] = Field(examples=["card"])


class PaymentOut(BaseModel):
    id: int
    order_id: int
    amount_cents: int
    currency: str
    method: str
    status: Literal["succeeded"]
    created_at: str


# ---------- Utilisateurs (étape 5) ----------
class UserProfile(BaseModel):
    """Profil PUBLIC. Volontairement sans email, téléphone ni mot de passe."""

    id: int
    display_name: str
    created_at: str


# ---------- Livreurs (bonus étape 9) ----------
class CourierPositionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lat: float = Field(ge=-90, le=90, examples=[48.8566])
    lng: float = Field(ge=-180, le=180, examples=[2.3522])


class CourierPositionOut(BaseModel):
    courier_id: int
    lat: float
    lng: float
    recorded_at: str
