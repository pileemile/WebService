# Contrat de l'API Miamzy — v1

> Version du contrat : **1.1.0** (voir le [journal des versions](#journal-des-versions)).
> Contrat lisible par une machine : [`openapi.json`](openapi.json), généré depuis le code (`python scripts/export_openapi.py`), et la doc interactive sur `http://127.0.0.1:8000/docs`.

## Conventions

| Sujet | Règle |
|---|---|
| Base URL | `http://<hôte>/v1` : toutes les routes sont versionnées |
| Format | JSON (`Content-Type: application/json`), UTF-8 |
| Prix | **centimes d'euro, entiers** (`1250` = 12,50 €). Champs suffixés `_cents`, devise dans `currency` (`"EUR"`) |
| Dates | **ISO 8601 en UTC**, à la seconde : `2026-11-20T10:15:00Z` |
| Identifiants | entiers positifs |
| URL | des noms, pas de verbes : l'action est portée par la méthode HTTP |
| Authentification | aucune pour l'instant (bloc 2) |
| Limite de débit | 100 requêtes / 60 s / client. Client = en-tête `X-API-Key` s'il est présent, sinon l'adresse IP. Réponses : `X-RateLimit-Limit`, `X-RateLimit-Remaining` ; en cas de dépassement : `429` + `Retry-After` |

## Forme unique des erreurs

Toutes les erreurs (4xx et 5xx) ont exactement cette forme :

```json
{
  "error": {
    "code": "EMPTY_CART",
    "message": "Le panier est vide : ajoutez au moins un article dans 'items', ...",
    "details": [{ "field": "body.items", "message": "doit contenir au moins 1 article" }]
  }
}
```

`code` est stable : un programme peut s'appuyer dessus. `message` est destiné à un humain. `details` peut être vide.

| HTTP | `code` | Quand |
|---|---|---|
| 400 | `INVALID_JSON` | corps JSON illisible |
| 400 | `IDEMPOTENCY_KEY_MISSING` / `IDEMPOTENCY_KEY_INVALID` | paiement sans en-tête `Idempotency-Key`, ou clé de plus de 255 caractères |
| 404 | `ORDER_NOT_FOUND`, `RESTAURANT_NOT_FOUND`, `USER_NOT_FOUND`, `COURIER_NOT_FOUND`, `POSITION_NOT_FOUND`, `NOT_FOUND` | ressource (ou route) inconnue |
| 405 | `METHOD_NOT_ALLOWED` | méthode non prévue sur la route |
| 409 | `ORDER_ALREADY_PAID` | paiement d'une commande déjà payée avec une **nouvelle** clé |
| 422 | `VALIDATION_ERROR` | champ manquant, de mauvais type, hors bornes, ou inconnu |
| 422 | `EMPTY_CART`, `USER_NOT_FOUND`, `MENU_ITEM_NOT_FOUND`, `INVALID_PROMO_CODE`, `IDEMPOTENCY_KEY_REUSED` | règle métier non respectée |
| 429 | `RATE_LIMITED` | trop de requêtes, voir `Retry-After` (secondes) |
| 500 | `INTERNAL_ERROR` | bug serveur, sans détail technique dans la réponse |

## Routes

| # | Besoin | Méthode et route | Entrée | Succès | Erreurs possibles |
|---|---|---|---|---|---|
| 1 | Lister les commandes | `GET /v1/orders` | query `limit` (1..∞, défaut 20, **plafonné à 100**), `cursor` (optionnel) | `200` `OrderPage` | 422, 429 |
| 2 | Consulter une commande | `GET /v1/orders/{order_id}` | — | `200` `OrderDetail` | 404, 429 |
| 3 | Créer une commande dans un restaurant | `POST /v1/restaurants/{restaurant_id}/orders` | body `OrderCreate` | `201` `OrderDetail` + en-tête `Location: /v1/orders/{id}` | 400, 404, 422, 429 |
| 4 | Payer une commande | `POST /v1/orders/{order_id}/payments` | en-tête **`Idempotency-Key`** (obligatoire) + body `PaymentCreate` | `201` `Payment` (rejeu : même statut et même corps) | 400, 404, 409, 422, 429 |
| 5 | Profil utilisateur | `GET /v1/users/{user_id}` | — | `200` `UserProfile` | 404, 429 |
| 9 | (bonus) Envoyer sa position de livreur | `PUT /v1/couriers/{courier_id}/position` | body `CourierPosition` | `200` `CourierPosition` | 404, 422, 429 (2 envois / s / livreur) |
| 9 | (bonus) Lire la position d'un livreur | `GET /v1/couriers/{courier_id}/position` | — | `200` `CourierPosition` | 404, 429 |

## Modèles

### `OrderCreate` (entrée)
| Champ | Type | Obligatoire | Règles |
|---|---|---|---|
| `user_id` | int | oui | > 0, utilisateur existant |
| `items` | liste de `{menu_item_id: int, quantity: int}` | oui | 1 à 50 lignes, `quantity` 1..50, articles du menu **de ce restaurant** |
| `promo_code` | string \| null | non (**v1.1**) | code actif ; insensible à la casse |

Les champs inconnus sont refusés (`422`). Le prix est **toujours calculé par le serveur** à partir du menu en base.

### `OrderSummary` (élément de liste) / `OrderDetail` (= Summary + `items`)
| Champ | Type | Depuis |
|---|---|---|
| `id` | int | 1.0 |
| `restaurant_id` | int | 1.0 |
| `user_id` | int (jamais l'utilisateur complet) | 1.0 |
| `status` | `"pending"` \| `"paid"` | 1.0 |
| `total_cents` | int : montant à payer | 1.0 |
| `currency` | `"EUR"` | 1.0 |
| `created_at` | date ISO 8601 UTC | 1.0 |
| `subtotal_cents` | int : avant réduction | **1.1** |
| `discount_cents` | int : `0` sans code promo | **1.1** |
| `promo_code` | string \| null | **1.1** |
| `items` *(détail seulement)* | liste de `{menu_item_id, name, unit_price_cents, quantity, line_total_cents}` | 1.0 |

### `OrderPage`
```json
{
  "data": [ OrderSummary, ... ],
  "pagination": { "limit": 20, "next_cursor": 4981, "has_more": true }
}
```
Page suivante : `GET /v1/orders?cursor=<next_cursor>` (et le même `limit`). Les commandes sont triées de la plus récente à la plus ancienne. `next_cursor` vaut `null` sur la dernière page.

### `PaymentCreate` (entrée) / `Payment` (sortie)
```json
// POST /v1/orders/5003/payments   +   Idempotency-Key: 47d1ed1d-b009-4fc6-bb70-4904c292f244
{ "method": "card" }                      // "card" | "paypal"

// 201
{ "id": 4012, "order_id": 5003, "amount_cents": 2080, "currency": "EUR",
  "method": "card", "status": "succeeded", "created_at": "2026-11-20T11:05:12Z" }
```
Le montant n'est pas envoyé par le client : c'est le `total_cents` de la commande.

Règles d'idempotence :
- la clé est générée par le **client** (UUID v4 recommandé), une par tentative de paiement, et **réutilisée telle quelle** pour chaque nouvel essai ;
- même clé et même requête → aucun nouveau paiement, la réponse d'origine est renvoyée à l'identique ;
- même clé mais requête différente (autre commande ou autre `method`) → `422 IDEMPOTENCY_KEY_REUSED` ;
- pas de clé → `400 IDEMPOTENCY_KEY_MISSING` ;
- nouvelle clé sur une commande déjà payée → `409 ORDER_ALREADY_PAID`.

### `UserProfile`
```json
{ "id": 1, "display_name": "Paul D.", "created_at": "2024-05-17T08:00:00Z" }
```
L'email, le téléphone et le mot de passe ne sont **jamais** renvoyés, par aucune route.

### `CourierPosition` (bonus)
Entrée `{ "lat": 48.8566, "lng": 2.3522 }` (lat −90..90, lng −180..180). Sortie : `{ "courier_id", "lat", "lng", "recorded_at" }`.

## Journal des versions

| Version | Date | Changement | Cassant ? |
|---|---|---|---|
| 1.0.0 | 2026-11-20 | Les 5 besoins, erreurs uniformes, pagination, paiement idempotent, limite de débit | — |
| 1.1.0 | 2026-11-20 | Codes promo : champ **optionnel** `promo_code` en entrée de `POST /v1/restaurants/{id}/orders` ; champs **ajoutés** `subtotal_cents`, `discount_cents`, `promo_code` en sortie. Aucun champ renommé ni supprimé, `total_cents` garde son sens (montant à payer). | **Non** → reste en `/v1` |
| 1.1.0 (bonus) | 2026-11-20 | Routes livreurs `PUT`/`GET /v1/couriers/{id}/position` | Non (ajout) |
