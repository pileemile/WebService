# Journal des décisions — API Miamzy

> Règle du TP : pas de réponse sans « parce que ».
> L'IA a exécuté. Chaque décision ci-dessous doit être relue, comprise et assumée par le groupe : modifiez celles avec lesquelles vous n'êtes pas d'accord, et le code avec.

## Étape 0 : choisir et décrire

| Décision | Choix | Parce que… |
|---|---|---|
| Langage | Python 3.11+ | c'est le langage que le groupe maîtrise le mieux : chaque ligne doit pouvoir être expliquée à la démo. |
| Framework | FastAPI | il valide les entrées à partir de types Python (Pydantic), il filtre les sorties avec `response_model` (utile pour l'étape 5) et il génère tout seul un contrat OpenAPI et une doc `/docs` qui suivent le code. |
| Base | SQLite, via le module `sqlite3` de la bibliothèque standard, **sans ORM** | rien à installer. Comme chaque requête SQL est écrite à la main, on peut montrer exactement ce qui est envoyé à la base (étape 3). SQLite suffit pour 5 000 commandes et un seul serveur ; l'étape 6 explique ce qui change avec plusieurs serveurs. |
| Prix | entiers en **centimes d'euro** (`*_cents`) | les flottants arrondissent mal (`0.1 + 0.2 != 0.3`) : une erreur d'un centime sur un paiement, c'est un litige. |
| Dates | ISO 8601 en **UTC** (`2026-11-20T10:15:00Z`) | format standard que tous les langages savent lire, et sans ambiguïté de fuseau. Le client convertit en heure locale. |
| Contrat | `CONTRAT.md` (lisible par un humain) + `openapi.json` (exporté depuis le code) | le Markdown sert à la discussion avec le front ; l'OpenAPI ne peut pas dériver du code puisqu'il est généré à partir de lui. |
| Données | `python -m app.seed` : 20 restaurants, 8 plats par restaurant, 50 utilisateurs, 5 000 commandes (≈ 80 % payées), 10 livreurs, 3 codes promo | graine aléatoire fixe : tout le groupe a la même base, donc les mêmes ids pendant la démo. |

## Étape 1 : les cinq routes

| Décision | Choix | Parce que… |
|---|---|---|
| Version | préfixe `/v1` sur toutes les routes | on pourra publier une `/v2` sans casser les applications déjà installées. |
| Pas de verbe dans l'URL | `POST /v1/orders/{id}/payments` et non `/payOrder` | l'action est portée par la méthode HTTP ; l'URL désigne une ressource (ici, un paiement de la commande). |
| Création de commande | `POST /v1/restaurants/{id}/orders` | le besoin est « créer une commande **dans un restaurant** » : la commande est rattachée à ce restaurant. |
| Code de création | `201 Created` + en-tête `Location: /v1/orders/{id}` | `201` dit qu'une ressource a été créée et `Location` dit où la trouver. Un `200` ne distingue pas une création d'une simple lecture. |
| Prix | calculé par le serveur à partir du menu en base, jamais envoyé par le client | sinon n'importe qui pourrait commander un burger à 1 centime. |
| Corps de la commande | l'utilisateur est désigné par `user_id` | il n'y a pas encore d'authentification (bloc 2). Ensuite, l'utilisateur viendra du jeton et ce champ disparaîtra… dans une `/v2`. |

## Étape 2 : des erreurs qui disent la vérité

| Décision | Choix | Parce que… |
|---|---|---|
| Forme unique | `{"error": {"code", "message", "details"}}` pour **toutes** les erreurs : les nôtres, celles de validation de FastAPI, les 404/405 du routeur et les 500 | le front écrit un seul code de gestion d'erreur. `code` est stable pour un programme, `message` dit à un humain quoi corriger, `details` pointe le champ en cause. |
| Panier vide | `422 EMPTY_CART` | le JSON est lisible et bien formé, c'est son **contenu** qui viole une règle métier : c'est le sens de 422. |
| JSON illisible | `400 INVALID_JSON` (gestionnaire de `RequestValidationError` qui repère `json_invalid`) | la requête elle-même est mal formée. C'est la faute du client, donc jamais 500. |
| Champs inconnus | refusés (`extra="forbid"`) | un champ mal nommé côté front (`qty` au lieu de `quantity`, cas 8 de la partie 1) donne une erreur claire au lieu d'être ignoré sans bruit. |
| 500 | message générique ; le détail ne va que dans les logs serveur | une trace d'erreur renvoyée au client donne des informations à un attaquant. |

## Étape 3 : une liste qui ne déborde jamais

| Décision | Choix | Parce que… |
|---|---|---|
| Taille par défaut | 20 | c'est ce qu'un écran de téléphone affiche, plus un peu de marge pour le défilement. |
| Maximum | 100, **plafonné en silence** (`limit=100000` donne 100 éléments, et `pagination.limit` vaut 100) | le client obtient une réponse utile au lieu d'une erreur, et il voit dans la réponse la taille réellement appliquée. |
| Technique | pagination **par curseur** (`WHERE id < :cursor ORDER BY id DESC LIMIT :n`) plutôt que `OFFSET` | avec `OFFSET 4900`, la base lit puis jette 4 900 lignes, et c'est de plus en plus lent à mesure qu'on avance. Avec le curseur, elle descend dans l'index de la clé primaire et ne lit que la page. Autre avantage : une commande créée pendant la lecture ne décale pas les pages (pas de doublon). |
| `LIMIT n+1` | on demande une ligne de plus que la page | c'est la façon la moins chère de savoir s'il existe une page suivante (`has_more`), sans faire de `COUNT(*)`. |

**Requête réellement envoyée à la base** (log du serveur lancé avec `MIAMZY_SQL_LOG=1`, pour `GET /v1/orders?limit=100000`) :

```sql
SELECT id, restaurant_id, user_id, status, subtotal_cents, discount_cents, total_cents, promo_code, created_at
FROM orders ORDER BY id DESC LIMIT 101
```

Page suivante (`?cursor=4901`) :

```sql
SELECT ... FROM orders WHERE id < 4901 ORDER BY id DESC LIMIT 101
-- EXPLAIN QUERY PLAN : SEARCH orders USING INTEGER PRIMARY KEY (rowid<?)
```

## Étape 4 : un paiement rejouable (étape la plus importante)

| Question | Choix | Parce que… |
|---|---|---|
| Qui crée la clé ? | **le client** (UUID v4), envoyée dans l'en-tête `Idempotency-Key` | seul le client sait que deux envois sont le **même** essai. Si le serveur générait la clé, une réponse perdue en route ferait générer une nouvelle clé au renvoi, et donc un second paiement. |
| Où est-elle stockée ? | dans la table `payments`, colonne `idempotency_key` **UNIQUE**, à côté d'une empreinte de la requête (`sha256(order_id|method)`) | la clé est écrite dans la **même transaction** que le paiement : soit les deux existent, soit aucun. La contrainte UNIQUE est le dernier rempart : même si deux requêtes passaient le contrôle en même temps, la base refuserait la deuxième ligne. |
| Combien de temps ? | aussi longtemps que le paiement, c'est-à-dire indéfiniment | un paiement est conservé de toute façon (comptabilité). Une durée de 24 h, comme chez Stripe, demanderait une table à part et une tâche de nettoyage, pour peu de gain ici. |
| Concurrence | transaction `BEGIN IMMEDIATE` | elle prend le verrou d'écriture dès le début : deux envois simultanés de la même clé sont traités l'un **après** l'autre, et le second voit le paiement créé par le premier. |
| Que renvoie le 2e envoi ? | le même `201` et le même corps que le 1er, sans en-tête spécifique au rejeu | le client obtient le reçu qu'il aurait dû recevoir la première fois. Les en-têtes de limitation de débit restent des métadonnées par requête et peuvent donc varier. |
| Et sans clé ? | `400 IDEMPOTENCY_KEY_MISSING`, avec un message qui explique comment faire | accepter un paiement sans clé, c'est accepter qu'il puisse être doublé. Mieux vaut refuser clairement. |
| Même clé, autre requête | `422 IDEMPOTENCY_KEY_REUSED` | la clé ne doit pas servir à rejouer une requête **différente** (autre commande) ; c'est un bug du client, et on le lui dit. |
| Nouvelle clé, commande déjà payée | `409 ORDER_ALREADY_PAID` | « une clé différente crée un nouveau paiement », oui, mais seulement s'il reste quelque chose à payer : une commande ne se paie pas deux fois. À la démo, on montre « nouvelle clé → nouveau paiement » sur une **autre** commande. |
| Montant | lu dans la commande (`total_cents`), jamais envoyé par le client | le client ne choisit pas combien il paie. |

## Étape 5 : un profil sans fuite

| Décision | Choix | Parce que… |
|---|---|---|
| Champs du profil | `id`, `display_name`, `created_at` | c'est le minimum utile à l'affichage. L'email, le téléphone et le hash du mot de passe ne servent à rien à un autre utilisateur, et un hash qui fuit peut être cassé hors ligne. |
| 1re barrière | `SELECT id, display_name, created_at` : jamais de `SELECT *` | si la donnée n'est pas lue, elle ne peut pas fuiter, même si quelqu'un modifie la réponse plus tard. |
| 2e barrière | `response_model=UserProfile` | FastAPI filtre la sortie : un champ en trop est retiré automatiquement. |
| Autres routes | les commandes ne contiennent que `user_id` | aucune route ne renvoie un utilisateur complet (vérifié par un test). |
| Mot de passe | PBKDF2-SHA256 salé, 100 000 itérations (`hashlib`, bibliothèque standard) | un hash lent et salé ; on ne stocke jamais le mot de passe en clair. |

## Étape 6 : un compteur à l'entrée

| Question | Choix | Parce que… |
|---|---|---|
| Que compte-t-on ? | la **clé d'API** (`X-API-Key`) si elle est présente, sinon l'**IP** | sans authentification, on n'a pas d'utilisateur. L'IP seule bloquerait tout un réseau d'entreprise ou un NAT d'opérateur mobile derrière une même adresse. Limite assumée : la clé n'est pas encore vérifiée, donc un abuseur peut en changer ; au bloc 2, ce sera l'utilisateur authentifié. |
| Limite | **100 requêtes / 60 s** par client | usage normal : ouvrir l'app, voir ses commandes, commander et payer, soit environ 10 à 20 requêtes par minute. 100, c'est 5× l'usage normal : un humain ne l'atteint jamais, une boucle folle l'atteint en moins d'une seconde. |
| Algorithme | fenêtre fixe (un compteur par client et par minute) | c'est le plus simple à expliquer et il se transpose directement en Redis (`INCR` + `EXPIRE`). Défaut connu : jusqu'à 2× la limite à cheval sur deux fenêtres ; acceptable ici. |
| Avant ou après la base ? | **avant** : middleware exécuté avant le routage, donc avant `get_db` | le but est de protéger la base. Une requête refusée n'ouvre aucune connexion (vérifié par un test). |
| Réponse | `429 RATE_LIMITED` + `Retry-After` (secondes avant la prochaine fenêtre) + `X-RateLimit-*` | un client correct sait combien de temps attendre au lieu de réessayer en boucle. |
| Résultat de la boucle de 200 requêtes | **100 × 200, 100 × 429** ; un client B reçoit 200 pendant ce temps | voir `preuves/etape6_rate_limit.txt`. |

**Et avec 3 serveurs ?** Les compteurs sont en mémoire **de chaque processus**. Derrière un répartiteur de charge, chaque serveur compte de son côté : un client peut faire 3 × 100 = 300 requêtes par minute, et sa limite change selon le serveur sur lequel il tombe. (C'est la même chose avec `uvicorn --workers 3` sur une seule machine.) La solution est un **compteur partagé** : Redis, avec `INCR rl:{client}:{fenêtre}` puis `EXPIRE` à 60 s. `INCR` est atomique, donc les 3 serveurs voient le même total, et Redis répond en moins d'une milliseconde, bien avant la base. Autre option : limiter dans le répartiteur ou l'API gateway (nginx `limit_req`, Kong…), avant même d'atteindre nos serveurs. Mauvaise idée : stocker le compteur dans la base principale, puisqu'on la solliciterait justement pour la protéger.

## Étape 7 : évolution sans casse (codes promo)

| Question | Choix | Parce que… |
|---|---|---|
| Faut-il une v2 ? | **Non**, on reste en `/v1` (contrat 1.0 → 1.1) | le changement est uniquement **additif** : un champ d'entrée **optionnel** (`promo_code`) et trois champs de sortie **ajoutés** (`subtotal_cents`, `discount_cents`, `promo_code`). Une application v1.0 n'envoie pas le nouveau champ, et elle ignore les champs qu'elle ne connaît pas. Aucun champ n'est renommé ou supprimé, et `total_cents` garde son sens : le montant à payer. |
| Que devient la v1 ? | elle **est** la version courante, donc rien à déprécier | une v2 n'est justifiée que par un changement cassant (renommer `total_cents`, rendre `promo_code` obligatoire…). Dans ce cas, on servirait `/v1` et `/v2` en parallèle et on annoncerait une date de fin pour `/v1` (en-têtes `Deprecation` / `Sunset`), sans couper les 40 000 applications installées. |
| Code invalide ou expiré | `422 INVALID_PROMO_CODE`, sans créer la commande | appliquer le prix plein en silence surprendrait le client au moment de payer. On lui dit et il choisit. Une ancienne application n'est pas concernée, puisqu'elle n'envoie jamais de code. |
| Calcul | `réduction = sous-total × % // 100` (arrondi au centime inférieur), `total = sous-total − réduction` | des entiers uniquement, et un arrondi déterministe. |
| Sans code | `discount_cents = 0`, `total_cents == subtotal_cents`, même prix qu'avant | vérifié par `test_commande_sans_code_promo_identique_a_avant`. |

## Étape 8 : le filet de sécurité

- 20 tests `pytest`, lancés avec **une seule commande** : `pytest`. Chaque test démarre sur une base neuve (base temporaire de 250 commandes), parce qu'un test qui dépend d'un autre finit par mentir.
- Le temps est figé dans les tests de limite de débit, parce qu'une fenêtre qui change pendant le test rendrait le test instable.
- Vérifié par sabotage (voir README) : retirer le plafond, l'idempotence, le 404 ou le compteur fait virer au rouge les tests correspondants.

## Étape 9 (bonus) : le téléphone du livreur

| Question | Choix | Parce que… |
|---|---|---|
| Ressource et méthode | `PUT /v1/couriers/{id}/position` (remplacement) | le livreur a **une** position courante qu'il remplace. `PUT` est idempotent : un renvoi réseau ne crée rien de plus. Un `POST` créerait une nouvelle ressource toutes les 5 s. |
| Garde-t-on tout ? | **non**, seulement la dernière position (une ligne par livreur, `INSERT ... ON CONFLICT DO UPDATE`) | le client veut savoir où est le livreur **maintenant**. 1 position / 5 s × 1 000 livreurs, c'est 17 millions de lignes par jour pour rien. Un historique (litiges, statistiques) irait dans un autre stockage. |
| Limite | **2 envois / seconde / livreur**, avec un compteur **par livreur** | l'usage normal est de 0,2 par seconde ; 2 par seconde laisse de la marge pour un rattrapage réseau. Le compteur est propre à chaque livreur, et la route est exclue du compteur par client : un téléphone détraqué (50 par seconde) reçoit des 429 sans ralentir les autres livreurs, même s'ils partagent la même IP d'opérateur. |

---

# Journal de décisions, bloc 2 — Groupe : Sebastian Tribet, Quentin Meleo, Emile Picard

> Même règle qu'au TP 1 : l'IA a exécuté, le groupe relit, comprend et assume chaque décision.
> Les points marqués **⚠ à valider** sont des choix où une autre option était défendable : changez-les si vous n'êtes pas d'accord.

## Étape 1 — Comptes et rôles

**Ce qu'on a décidé**

| Action | client | livreur (`courier`) | admin | partenaire (jeton limité) |
|---|---|---|---|---|
| S'inscrire, se connecter (`/v1/auth/*`) | public | public | public | — |
| Lister des commandes `GET /v1/orders` | les siennes | celles qu'il livre | toutes | 403 |
| Consulter une commande `GET /v1/orders/{id}` | la sienne, sinon 404 | une qu'il livre, sinon 404 | toutes | 403 |
| Créer une commande `POST /v1/restaurants/{id}/orders` | oui, pour lui-même | 403 | 403 | 403 |
| Payer `POST /v1/orders/{id}/payments` | sa commande, sinon 404 | 403 | 403 | 403 |
| Passer à « livrée » `PATCH /v1/orders/{id}` | 403 | une qu'il livre | oui | 403 |
| Voir / modifier son profil `/v1/users/me` | oui (nom, téléphone) | oui | oui | 403 |
| Profil `GET /v1/users/{id}` | le sien, sinon 404 | le sien | tous | 403 |
| Chercher un restaurant `GET /v1/restaurants?q=` | oui | oui | oui | 403 |
| Envoyer une position `PUT /v1/couriers/{id}/position` | 403 | la sienne seulement | 403 | 403 |
| Lire une position `GET /v1/couriers/{id}/position` | son livreur en cours | la sienne | toutes | 403 |
| Toutes les commandes `GET /v1/admin/orders` | 403 | 403 | oui | 403 |
| Émettre / révoquer un jeton partenaire `/v1/admin/partner-tokens` | 403 | 403 | oui | 403 |
| Commandes d'un restaurant `GET /v1/restaurants/{id}/orders` | 403 | 403 | oui | son restaurant seulement |

- Mot de passe : **Argon2id** (`argon2-cffi`, paramètres par défaut : 64 Mo de mémoire, 3 passes, sel aléatoire de 16 octets inclus dans l'empreinte).
- Créer un admin : **personne via l'API**. Seul quelqu'un qui a accès au serveur le peut : `python -m app.create_admin <email> <nom>` (mot de passe demandé sans écho).
- Inscription `POST /v1/auth/register` : le rôle est écrit en dur (`'client'`) dans l'`INSERT`, il n'est jamais lu dans la requête. Un corps qui contient `"role"` est refusé (422, aucun compte créé). **⚠ à valider** : l'autre option est d'ignorer ce champ et de créer quand même le client (`extra="ignore"`). On a gardé la règle du TP 1 (« champs inconnus refusés ») : le client apprend que son champ n'a servi à rien, au lieu de croire qu'il a été pris en compte.
- Jeu de données : 4 comptes de démo (2 clients, 1 livreuse, 1 admin) dont le mot de passe vient de `.env`. Les 46 autres utilisateurs ont l'empreinte `!`, qui ne correspond à aucun mot de passe : personne ne peut se connecter à leur place.
- L'inscription d'un e-mail déjà pris renvoie `409 EMAIL_ALREADY_USED`.

**Pourquoi**
- Pas SHA-256 : c'est une fonction **rapide**, faite pour vérifier des fichiers. Un GPU en calcule des milliards par seconde. Si la base fuit, tous les mots de passe courants tombent en quelques minutes, et sans sel, deux comptes au même mot de passe ont la même empreinte. Argon2id est **lent exprès** (~50 ms) et demande 64 Mo par essai, ce qui rend les GPU inefficaces : quelques dizaines d'essais par seconde au lieu de milliards.
- Un admin créé par l'API serait une porte d'entrée : il suffirait d'une faille dans cette route. Les admins sont rares, la ligne de commande suffit.
- Le tableau des droits est écrit **avant** le code : `policy.py` (rôles) et les `WHERE` des requêtes (propriété) en sont la traduction directe.

**Ce qu'on a écarté, et pourquoi**
- PBKDF2 (utilisé au TP 1) : correct, mais peu gourmand en mémoire, donc plus facile à paralléliser sur GPU qu'Argon2id. bcrypt : correct aussi, mais tronque les mots de passe à 72 octets.
- Une route « promouvoir en admin » : voir plus haut.
- Masquer l'existence d'un e-mail à l'inscription (toujours répondre « vérifiez vos e-mails ») : c'est la vraie protection contre l'énumération par l'inscription, mais il faut un envoi d'e-mails. Limite connue, acceptée à ce stade : l'inscription reste limitée à 100 requêtes par minute et par IP.

## Étape 2 — Une connexion qui rend un jeton

**Ce qu'on a décidé**
- `POST /v1/auth/login` → `200 {"access_token", "token_type": "bearer", "expires_in": 900}`.
- Contenu du jeton : `sub` (id), `typ` (`user`), `role`, `courier_id` pour un livreur, `iss`, `aud`, `iat`, `exp`, `jti`.
- Jamais dedans : e-mail, téléphone, mot de passe, empreinte.
- Algorithme : **HS256** (HMAC-SHA256), clé de 64 caractères aléatoires lue dans `.env`.
- Durée de vie : **15 minutes** (`MIAMZY_JWT_TTL_SECONDS`, plafonnée à 900 dans `config.py`). À l'expiration : `401 TOKEN_EXPIRED`, le client se reconnecte.
- Mauvais identifiants : `401 INVALID_CREDENTIALS`, « E-mail ou mot de passe incorrect. », **identique** que le compte existe ou non. Pour un compte inconnu, on vérifie quand même un mot de passe factice, pour que la réponse prenne le même temps.
- Toutes les routes répondent `401` sans jeton (`AUTH_REQUIRED`, `TOKEN_INVALID` ou `TOKEN_EXPIRED`) avec l'en-tête `WWW-Authenticate: Bearer`.

**Pourquoi**
- Un JWT n'est **pas chiffré** : base64 se décode sans clé (jwt.io). Tout ce qu'on y met est public. Le rôle peut y figurer parce qu'il est **signé** : le lire ne permet pas de le changer.
- HS256 : une seule API émet et vérifie les jetons, une clé partagée suffit. RS256 (clé privée / clé publique) n'apporte quelque chose que si d'autres services doivent vérifier nos jetons sans pouvoir en émettre.
- 15 minutes : un jeton volé ne sert que 15 minutes au plus. Le rôle est dans le jeton : un compte rétrogradé garde son ancien rôle jusqu'à l'expiration, 15 minutes au pire.
- Distinguer `TOKEN_EXPIRED` de `TOKEN_INVALID` aide l'application à savoir qu'il faut se reconnecter, sans rien apprendre d'utile à un attaquant.

**Ce qu'on a écarté, et pourquoi**
- Jeton de rafraîchissement (refresh token) : utile pour ne pas redemander le mot de passe toutes les 15 minutes, mais il demande un stockage et une révocation côté serveur. Hors du périmètre de l'étape.
- Relire l'utilisateur en base à chaque requête : on saurait tout de suite qu'un compte a été supprimé, mais on perdrait l'intérêt du jeton (vérifier sans aller en base). 15 minutes de décalage sont acceptées.

## Étape 3 — Un jeton qu'on ne peut pas modifier

**Ce qu'on a décidé**
- Le jeton est **vérifié**, jamais seulement décodé : `jwt.decode(token, clé, algorithms=["HS256"], audience=..., issuer=..., options={"require": [...]})` dans `app/security.py`.
- `algorithms=["HS256"]` est une liste **fermée** : un jeton `"alg": "none"` (sans signature) ou signé avec un autre algorithme est refusé.
- Les trois attaques donnent `401 TOKEN_INVALID` : rôle modifié à la main, jeton sans signature, jeton signé avec une autre clé.

**Pourquoi**
- Cas 3 de la partie 1 : `JSON.parse(atob(...))` lit le contenu sans regarder la signature. Il suffit alors de remplacer `"membre"` par `"coach"`. Ici, la signature est recalculée avec **notre** clé : une seule lettre changée dans le contenu, et la signature ne correspond plus.
- Laisser le jeton choisir son algorithme, c'est laisser l'attaquant choisir `none`.

**Ce qu'on a écarté** : écrire notre propre vérification HMAC. Une bibliothèque éprouvée (PyJWT) gère déjà les pièges : comparaison en temps constant, algorithme `none`, champs obligatoires.

## Étape 4 — Chacun ses commandes

**Ce qu'on a décidé**
- L'identité vient **uniquement du jeton vérifié** (`principal.user_id`), jamais de l'URL ni du corps.
- Elle est mise **dans la requête SQL** : `WHERE id = ? AND user_id = ?` pour un client, `AND courier_id = ?` pour un livreur, rien pour l'admin (`visibility()` dans `orders.py`).
- La commande ou le profil d'un autre : **404**, la même réponse que pour un id qui n'existe pas.
- Payer la commande d'un autre : **404**, et rien n'est écrit. La propriété est vérifiée **avant** de regarder la clé d'idempotence, et l'empreinte de la requête inclut l'utilisateur. Sans cela, renvoyer la clé de Bilal sur la commande de Bilal aurait renvoyé son reçu à Alice.
- L'ancien champ `user_id` du corps de commande est toléré s'il vaut l'id du jeton (compatibilité avec le TP 1), sinon `403`.

**Pourquoi**
- Cas 1 (le bulletin de Léa) : être connecté ne veut pas dire avoir le droit. Si l'id de l'URL suffisait, il suffirait d'incrémenter un nombre pour tout lire.
- 404 plutôt que 403 : un 403 confirmerait que la commande existe. On pourrait alors compter les commandes de Miamzy et deviner son activité en essayant les ids un par un. Pour l'utilisateur légitime, la différence ne change rien.
- Mettre le filtre dans le `WHERE` (plutôt que lire puis comparer en Python) : la donnée d'un autre ne sort jamais de la base, même si quelqu'un oublie la comparaison plus tard.

**Ce qu'on a écarté** : le 403 (voir plus haut), et des identifiants aléatoires (UUID) à la place des entiers. Ils rendent les ids difficiles à deviner, mais ce n'est pas un contrôle d'accès : un id qui fuit (capture d'écran, journal) reste exploitable.

## Étape 5 — Des routes réservées

**Ce qu'on a décidé**
- `GET /v1/admin/orders` (toutes les commandes, filtre facultatif `status`) : admin → 200, client ou livreur → 403, sans jeton → 401.
- `PATCH /v1/orders/{id}` `{"status": "delivered"}` : un livreur, pour une commande payée **qu'il livre**. Un client → 403. Seule transition permise : `paid` → `delivered`, sinon `409 INVALID_STATUS_TRANSITION`.
- Une commande payée est confiée au livreur qui a le moins de livraisons en cours.
- **Refus par défaut** : `enforce_policy` est une dépendance **globale** de l'application (`FastAPI(dependencies=[...])`). Chaque route déclare sa règle avec `@allow(...)` ou `@public`. Une route **sans** règle répond 401 sans jeton, et 403 avec n'importe quel jeton, même admin.

**Pourquoi**
- Cas 5 (le bouton invisible) : cacher un bouton dans le front ne protège rien, l'URL se lit dans le code téléchargé par tout le monde. La règle doit être dans l'API.
- Contrôle global : sur une nouvelle route, oublier la règle **ferme** la route au lieu de l'ouvrir. Deux tests le vérifient : toutes les routes ont une règle, et une route ajoutée sans règle est fermée.
- La dépendance globale s'exécute avant la route, donc avant l'ouverture de la connexion à la base.

**Ce qu'on a écarté** : mettre `Depends(require_admin)` route par route, parce que c'est justement ce qu'on oublie un jour. Et un middleware : il ne connaît pas encore la route appelée, il faudrait dupliquer la liste des chemins.

## Étape 6 — Une connexion qu'on ne peut pas forcer

**Ce qu'on a décidé**
- On compte les **échecs**, **par compte (e-mail) et par IP** :
  - 5 échecs en 15 min sur un compte → compte bloqué **15 min** ;
  - 20 échecs en 15 min depuis une IP → IP bloquée 15 min.
- Pendant le blocage : `429 TOO_MANY_LOGIN_ATTEMPTS` + `Retry-After`, **même avec le bon mot de passe** (le blocage est vérifié avant le mot de passe).
- Un succès remet à zéro le compteur du compte.
- Le compteur existe aussi pour un e-mail **inconnu** : sinon, seuls les vrais comptes se bloqueraient, et le blocage révélerait quels comptes existent.
- Journal `miamzy.security` : chaque échec avec l'e-mail, l'IP et les compteurs. **Jamais le mot de passe tenté** (un test le vérifie).

**Pourquoi**
- La limite du TP 1 (100 requêtes/min/IP) ne suffit pas : c'est 144 000 essais par jour et par IP, et un botnet a des milliers d'IP. Le compteur par compte arrête l'attaque sur **un** compte, quel que soit le nombre d'IP. Le compteur par IP arrête l'essai d'**un** mot de passe courant sur des milliers de comptes (password spraying), qui ne déclenche jamais le compteur par compte.
- Ne jamais journaliser le mot de passe tenté : c'est souvent le vrai mot de passe avec une faute de frappe, ou celui d'un autre site. Un journal est lu par plus de monde que la base.

**Ce qu'on a écarté, et pourquoi**
- Bloquer définitivement un compte : un attaquant pourrait bloquer n'importe qui en 5 essais (déni de service). 15 minutes limitent ce risque. Limite connue : ce blocage temporaire reste possible ; la vraie réponse est un CAPTCHA ou un délai progressif.
- Compteurs en base : comme à l'étape 6 du TP 1, ils sont en mémoire du processus (même limite multi-serveurs, même réponse : Redis).

## Étape 7 — Des champs et des valeurs vérifiés

**Ce qu'on a décidé** (liste blanche par route, schémas Pydantic avec `extra="forbid"`)

| Route d'écriture | Champs acceptés | Valeurs permises | Calculé par le serveur, jamais reçu |
|---|---|---|---|
| `POST /v1/auth/register` | `email`, `password`, `display_name`, `phone` | e-mail valide, mot de passe de 12 à 128 caractères, nom de 1 à 50 | `id`, `role` (toujours `client`), `created_at`, empreinte |
| `PATCH /v1/users/me` | `display_name`, `phone` | nom de 1 à 50, téléphone `+33 6 …` | `role`, `email`, `id` |
| `POST /v1/restaurants/{id}/orders` | `items[].menu_item_id`, `items[].quantity`, `promo_code` | quantité de 1 à 50, au plus 50 lignes | prix, sous-total, remise, total, statut, `user_id` (jeton), livreur |
| `POST /v1/orders/{id}/payments` | `method` | `card`, `paypal` | montant, statut |
| `PATCH /v1/orders/{id}` | `status` | `pending`, `paid`, `delivered` | `delivered_at` |
| `POST /v1/admin/partner-tokens` | `partner_name`, `restaurant_id` | — | `scope` (`orders:read`), dates |

- `"role": "admin"` envoyé sur son profil → **422**, et rien n'est modifié en base.
- Quantité négative → 422. Statut inconnu → 422.
- Prix envoyé (`total_cents`, `unit_price_cents`, …) → **422, aucune commande créée**. Le prix envoyé n'est jamais lu, puisqu'aucun champ de prix n'existe dans le schéma. **⚠ à valider** : le sujet dit « le prix envoyé est ignoré ». Notre version va plus loin : elle refuse la requête au lieu de l'accepter en silence. Pour l'ignorer à la place, passer `OrderCreate` et `OrderItemIn` en `extra="ignore"`.
- Les mises à jour écrivent chaque colonne à la main (`UPDATE users SET display_name = ?`) : jamais de nom de colonne venu de la requête.

**Pourquoi**
- Cas 6 (le tarif qui n'existe pas) : la liste déroulante du front n'empêche rien, n'importe qui envoie le JSON qu'il veut avec curl. Deux listes côté serveur : celle des **champs** (le schéma) et celle des **valeurs** (`Literal`, bornes).
- Cas 9 : `Object.entries(req.body.fields)` transforme n'importe quel champ envoyé en colonne modifiée, `role` compris. Nos `UPDATE` ne touchent que des colonnes écrites dans le code.

## Étape 8 — Une recherche sans injection

**Ce qu'on a décidé**
- `GET /v1/restaurants?q=piz` : recherche « contient » sur le nom, insensible à la casse, 20 résultats au plus.
- Requête **paramétrée** : `"SELECT ... WHERE name LIKE ? ESCAPE '\' ORDER BY name LIMIT ?"` avec le motif en paramètre. `%` et `_` tapés par l'utilisateur sont échappés, sinon `?q=%` renverrait toute la table.
- Pas d'ORM, donc tout le SQL est écrit à la main. Les seules f-strings SQL du projet insèrent **nos constantes** (listes de colonnes, conditions choisies selon le rôle) ; toute valeur passe par `?`. Un test parcourt le code (module `ast`) et échoue si une autre variable est collée dans une requête.

**Pourquoi**
- Cas 7 : en collant le texte, `' OR '1'='1` ferme la chaîne et ajoute une condition toujours vraie, et la base renvoie toute la table. Avec `UNION SELECT`, la même faille lit **toute la base** (la table des utilisateurs, par exemple). Avec un paramètre, la requête est compilée **avant** que la valeur arrive : la valeur ne peut plus changer la structure de la requête, ce n'est qu'une chaîne à chercher.
- Un ORM protège par défaut, mais pas d'office : `text()`, `raw()` ou une f-string passée à `execute` réintroduisent la faille.

## Étape 9 — Aucun secret dans le code

**Ce qu'on a décidé**
- Nos secrets : `MIAMZY_JWT_SECRET` (clé de signature), `MIAMZY_DEMO_PASSWORD` (comptes de démo). Les jetons partenaires sont montrés une seule fois et **jamais stockés** (la base ne garde que leur `jti`). Pas de mot de passe de base : SQLite est un fichier local.
- Ils vivent dans `.env`, **ignoré par Git**, lu par `python-dotenv` au démarrage. `.env.example` (versionné) liste les variables, sans valeurs.
- Un nouveau membre : `cp .env.example .env`, puis il génère **sa propre** clé (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) et choisit son mot de passe de démo. Il n'y a rien à se transmettre : chaque machine a ses secrets. En production, ils viendraient du gestionnaire de secrets de l'hébergeur.
- L'API **refuse de démarrer** sans clé ou avec une clé de moins de 32 caractères.
- Historique Git vérifié (`preuves/bloc2/etape9_secrets.txt`). Les anciens mots de passe `motdepasseN` du seed du TP 1 sont dans l'historique : on les considère comme publics, et ils ne permettent plus aucune connexion.

**Pourquoi**
- Cas 8 : Git n'oublie rien. Un secret commité puis retiré reste lisible avec `git show`. Un secret qui a fuité ne se cache pas, il se **remplace**.
- Avec la clé de signature, n'importe qui fabrique un jeton admin valide : c'est le secret le plus critique du projet.

**Ce qu'on a écarté** : une clé par défaut dans le code « pour le développement ». Elle finit toujours en production.

## Étape 10 — Un jeton partenaire en lecture seule

**Ce qu'on a décidé**
- `POST /v1/admin/partner-tokens {"partner_name", "restaurant_id"}` (admin) émet un JWT `typ: partner` limité de trois façons :
  - **à qui** : `sub: partner:<id>` ;
  - **à quoi** : `scope: orders:read` + `restaurant_id` ;
  - **pour combien de temps** : 30 jours, révocable avant.
- Vérification : la route déclare `@allow("admin", scope="orders:read")`. Un jeton partenaire n'a **aucun rôle** : il est refusé (403) partout où la route n'accepte pas explicitement son droit. La route vérifie ensuite que le restaurant demandé est le sien (sinon 403).
- Révocation : `DELETE /v1/admin/partner-tokens/{id}` marque `revoked_at`. À chaque requête d'un partenaire, on vérifie en base que son jeton n'est pas révoqué (`401 TOKEN_REVOKED`). Les autres partenaires et les utilisateurs ne sont pas touchés.

**Pourquoi**
- Cas 4 (le partenaire nutrition) : une clé d'API qui ouvre tout donne au partenaire accès à 12 000 adhérents au lieu de 300. Ici, un partenaire ne lit que **son** restaurant, et ne peut rien écrire.
- Révoquer **un** jeton plutôt que changer la clé de signature : changer la clé déconnecterait tout le monde.
- Durée longue (30 jours) mais révocable, parce qu'un service n'a pas d'humain pour se reconnecter toutes les 15 minutes. On paie la révocabilité d'une lecture en base par requête partenaire.

**Ce qu'on a écarté** : OAuth 2 `client_credentials` pour ce partenaire. Notre jeton émis par l'admin en est l'idée, sans le protocole. L'écran de consentement est traité au bonus (étape 12).

## Étape 11 — Les tests de sécurité

- `pytest` lance **tout** : les 21 tests du TP 1 (adaptés : la fixture `client` est connectée en tant qu'Alice), 54 tests de sécurité (`tests/test_securite.py`) et 20 tests du bonus (`tests/test_bonus_oauth.py`), 95 au total.
- Chaque test d'attaque vérifie **le refus et l'absence d'effet** (bon code d'erreur, et rien de modifié en base).
- Comptes et jetons des tests : le seed crée les 4 comptes de démo dans une base temporaire, avec un mot de passe tiré au hasard. Les jetons sont émis par `security.create_user_token`, la même fonction que la route de connexion. La clé de signature des tests est tirée au hasard à chaque lancement : le `.env` du développeur n'est jamais utilisé.
- Vérifié par sabotage (voir README) : retirer la vérification de signature, le filtre par propriétaire, la requête paramétrée, le refus par défaut ou le blocage de connexion fait passer les tests correspondants au rouge.

**Attaques rejouées** : appel sans jeton, jeton au rôle modifié, jeton sans signature, jeton d'une autre clé, jeton expiré, énumération de comptes, IDOR sur commande, profil et paiement, rejeu de la clé d'idempotence d'un autre, route admin appelée par un client, route oubliée, force brute, devenir admin via son profil ou l'inscription, prix envoyé par le client, injection SQL (5 charges), partenaire qui écrit ou lit un autre restaurant, jeton partenaire révoqué, inondation de la route d'un livreur.

## Étape 12 (bonus) — L'écran d'autorisation

**Ce qu'on a décidé**
- Le flux standard **OAuth 2 « code d'autorisation » avec PKCE** (RFC 6749 et 7636), réduit à l'essentiel :
  1. l'appli (démo : *Budget Repas*, `scripts/appli_partenaire.py`) envoie le navigateur du client sur `GET /v1/oauth/authorize?client_id=…&redirect_uri=…&scope=orders:read&state=…&code_challenge=…` ;
  2. Miamzy affiche « **Cette application souhaite lire vos commandes** », ce qu'elle pourra faire et ce qu'elle ne pourra pas faire, puis **Refuser / Autoriser**. Le client s'identifie **sur la page Miamzy** ;
  3. **Refuser** → retour vers l'appli avec `error=access_denied`, rien n'est créé. **Autoriser** → un **accord** (table `oauth_grants`) et un **code** (60 s, usage unique, stocké en empreinte SHA-256) renvoyé à l'appli ;
  4. l'appli échange le code contre un jeton (`POST /v1/oauth/token`) en envoyant son `code_verifier`, que seule elle connaît ;
  5. le jeton (`typ: delegated`, `sub` = le client, `scope: orders:read`, `grant_id`, valable 1 h) n'ouvre que `GET /v1/orders` et `GET /v1/orders/{id}`, filtrés sur **ce** client. Toute autre route répond 403, y compris le profil (e-mail, téléphone).
- **Révocation** : `GET /v1/users/me/authorizations` liste les applis autorisées, `DELETE /v1/users/me/authorizations/{id}` retire l'accord. Chaque requête d'un jeton délégué vérifie en base que l'accord tient toujours : les jetons de l'appli sont refusés **dès la requête suivante** (`401 TOKEN_REVOKED`).
- Pages : le contenu est échappé (`html.escape`). Les en-têtes `X-Frame-Options: DENY` et `frame-ancestors 'none'` empêchent l'affichage dans un cadre, et `form-action` limite l'envoi du formulaire à Miamzy et à l'adresse de retour enregistrée. On ajoute `Referrer-Policy: no-referrer` et `Cache-Control: no-store`.

**Pourquoi**
- Cas 4 (le partenaire nutrition) : c'est le fonctionnement qu'il aurait fallu. Le **client** clique, et l'appli reçoit un jeton limité **à qui** (ce client), **à quoi** (lire ses commandes) et **pour combien de temps** (1 h, révocable).
- L'appli ne voit jamais le mot de passe : on ne donne pas ses clés à un tiers pour qu'il lise une seule chose.
- **Adresse de retour enregistrée et comparée à l'identique** : sinon, un lien piégé `redirect_uri=https://pirate…` ferait envoyer le code à l'attaquant (redirection ouverte). Tant que l'appli et son adresse ne sont pas vérifiées, on affiche une erreur et on ne redirige **jamais**.
- **PKCE** plutôt qu'un secret d'appli : un code intercepté (historique du navigateur, journal d'un proxy) ne sert à rien sans le `code_verifier`. Et il n'y a aucun secret à stocker dans l'appli de démo, ni dans notre dépôt.
- `state` : l'appli vérifie que le retour correspond à une demande qu'elle a faite (CSRF sur la page de retour).
- Code **rejoué** → l'accord entier est révoqué : un second usage signifie que le code a été volé.
- Le formulaire de la page passe par le **même** contrôle que `POST /v1/auth/login` (`verify_credentials`) : le blocage après 5 échecs s'applique, et les échecs des deux portes s'additionnent. Sinon, la page serait une porte dérobée pour la force brute.
- Seul un compte **client** peut autoriser : il n'y a que lui qui ait des commandes à partager.
- Anti-clickjacking : un site piégé ne peut pas afficher la page dans un cadre invisible pour faire cliquer « Autoriser ».

**Ce qu'on a écarté, et pourquoi**
- Le format d'erreur OAuth (`{"error": "invalid_grant"}`) : on garde la forme unique de l'API (`{"error": {"code": "INVALID_GRANT", ...}}`). **⚠ à valider** : une vraie bibliothèque cliente OAuth attend le format standard.
- Le jeton de rafraîchissement : au bout d'1 h, l'appli redemande l'accès. C'est plus simple, et chaque accès reste visible pour le client.
- Une session (cookie) sur Miamzy pour ne pas retaper son mot de passe : il faudrait alors une protection CSRF sur le formulaire. Ici, le formulaire contient les identifiants, donc une requête forgée ne peut rien obtenir sans eux.
- Le portail des applis (inscription d'une appli par un développeur) : l'appli de démo est créée par le seed.

## Autres changements du bloc 2

| Décision | Parce que |
|---|---|
| Limite de débit (TP 1, étape 6) : le client est identifié par l'utilisateur de son **jeton vérifié**, sinon par l'IP. L'en-tête `X-API-Key` n'est plus utilisé. | `X-API-Key` n'était pas vérifié : en changer à chaque requête donnait un compteur neuf (test `test_changer_de_x_api_key_ne_remet_pas_le_compteur_a_zero`). Vérifier un JWT ne demande que du calcul, pas la base : le compteur reste avant la base. |
| Limite des positions de livreur : compteur par livreur **et par appelant**. | Sinon, un inconnu qui inonde `PUT /v1/couriers/1/position` vide le compteur du vrai livreur 1 (déni de service). |
| Contrat : version **2.0.0**. | L'authentification est un changement cassant : une application du TP 1 sans jeton reçoit 401. Les routes restent en `/v1` parce que le sujet impose de protéger **ces** routes ; dans un vrai déploiement, on annoncerait la date de bascule aux applications installées. |
| Nouveaux champs de commande : `courier_id`, `delivered_at`, statut `delivered`. | Ajouts non cassants, nécessaires au rôle de livreur. |
