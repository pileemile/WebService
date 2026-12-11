"""Formes des entrées / sorties (le contrat, en code). Prix en centimes d'euro (entiers), dates ISO 8601 UTC."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import config

OrderStatus = Literal["pending", "paid", "delivered"]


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
    # Liste blanche (bloc 2, étape 7) : AUCUN champ de prix, de total, de statut ou de remise n'est
    # accepté. Tout cela est calculé par le serveur. Un champ en plus -> 422, la commande n'est pas créée.
    model_config = ConfigDict(extra="forbid")

    # Bloc 2 : l'utilisateur vient du JETON. Champ gardé (facultatif) pour ne pas casser les applis v1.0 ;
    # s'il est envoyé, il doit désigner l'utilisateur connecté, sinon 403.
    user_id: int | None = Field(
        default=None, gt=0, examples=[1], description="Obsolète (bloc 2) : déduit du jeton. Toléré s'il vaut votre id."
    )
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
    status: OrderStatus
    total_cents: int
    currency: str
    created_at: str
    # --- champs ajoutés en v1.1 (étape 7) : ajout = non cassant ---
    subtotal_cents: int
    discount_cents: int
    promo_code: str | None
    # --- bloc 2 (ajouts, non cassants) ---
    courier_id: int | None
    delivered_at: str | None


class OrderDetail(OrderSummary):
    items: list[OrderItemOut]


class Pagination(BaseModel):
    limit: int
    next_cursor: int | None
    has_more: bool


class OrderPage(BaseModel):
    data: list[OrderSummary]
    pagination: Pagination


class OrderStatusUpdate(BaseModel):
    """Bloc 2, étape 5 : le livreur passe une commande à « livrée ». Seul champ modifiable : status."""

    model_config = ConfigDict(extra="forbid")

    status: OrderStatus = Field(examples=["delivered"])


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


class MyProfile(UserProfile):
    """Mon propre profil (GET /v1/users/me) : mes coordonnées et mon rôle, jamais mon mot de passe."""

    email: str
    phone: str | None
    role: Literal["client", "courier", "admin"]


class ProfileUpdate(BaseModel):
    """Bloc 2, étape 7 : les SEULS champs qu'un utilisateur peut modifier sur lui-même.

    Pas de role, pas d'email, pas d'id, pas de password_hash : envoyés, ils sont refusés (422)
    et rien n'est modifié.
    """

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=50, examples=["Alice M."])
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9 ]{6,20}$", examples=["+33 6 12 34 56 78"])


# ---------- Authentification (bloc 2, étapes 1 et 2) ----------
_EMAIL_PATTERN = r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$"


class RegisterIn(BaseModel):
    # Pas de champ role : une inscription crée TOUJOURS un client. Envoyer "role" -> 422, aucun compte créé.
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=254, pattern=_EMAIL_PATTERN, examples=["nouveau@example.com"])
    password: str = Field(min_length=config.PASSWORD_MIN_LENGTH, max_length=128, examples=["une phrase de passe longue"])
    display_name: str = Field(min_length=1, max_length=50, examples=["Nouveau C."])
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9 ]{6,20}$")

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return v.strip().lower()


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254, examples=["alice@miamzy.test"])
    # Pas de longueur minimale ici : on ne donne aucun indice sur la règle des mots de passe.
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"]
    expires_in: int  # secondes


# ---------- Restaurants (bloc 2, étape 8 : recherche) ----------
class Restaurant(BaseModel):
    id: int
    name: str
    city: str


class RestaurantList(BaseModel):
    data: list[Restaurant]


# ---------- Partenaires (bloc 2, étape 10) ----------
class PartnerTokenCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    partner_name: str = Field(min_length=1, max_length=80, examples=["StatResto"])
    restaurant_id: int = Field(gt=0, examples=[1])


class PartnerTokenInfo(BaseModel):
    id: int
    partner_name: str
    restaurant_id: int
    scope: Literal["orders:read"]
    created_at: str
    expires_at: str
    revoked_at: str | None


class AuthorizationOut(BaseModel):
    """Bonus étape 12 : une application que le client a autorisée."""

    id: int
    client_id: str
    client_name: str
    scope: str
    created_at: str
    revoked_at: str | None


class PartnerTokenIssued(PartnerTokenInfo):
    access_token: str  # montré UNE seule fois, jamais stocké par l'API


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
