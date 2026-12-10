# Études de cas — Groupe : ..............

# Cas 1

Des verbes dans les URL, un nommage incohérent, et un GET qui supprime des données. Sécurité : un robot d'indexation, un préchargement du navigateur ou un efface les notes d’un élève.

REST : les noms doivent désigner les ressources, les actions doivent être exprimées par les méthodes HTTP. Un GET doit être sans effet (sans modification).

*Correction :*

GET /v1/students

DELETE /v1/students/4

GET /v1/notes

PATCH /v1/notes/{id}

GET /v1/students/4/notes

Danger de la dernière ligne : un GET qui modifie peut être déclenché sans action volontaire (lien, cache, robot, CSRF).

# Cas 2

L'erreur est renvoyée avec un 200 OK, donc l'application croit que la réservation a réussi. Deux spectateurs pour la place F7, conflit dans la salle, remboursement. Codes de statut HTTP corrects et messages d’erreur explicites.

*Correction :*

HTTP/1.1 409 Conflict

Content-Type: application/problem+json

{ “code": “SEAT_ALREADY_BOOKED",

“title": “Place déjà réservée",

“detail": “La place F7 de la séance 12 vient d'être réservée. Choisissez-en une autre.” }

E42 : seul le développeur back sait ce que ça veut dire. Ni le front, ni l'utilisateur ne peuvent le comprendre.

# Cas 3

L’API renvoie les 80 000 produits pour en afficher 12. Scalabilité : environ 6 600 fois trop de données, une base surchargée, la 4G des visiteurs gaspillée, des clients qui partent. Pagination (et ne renvoyer que les champs nécessaires).

*Correction :*

GET /v1/products?limit=12&page=1

→ 200 { “data": [ …12 produits… ],

“pagination": { “page": 1, “limit": 12, “total": 80000, “next": “/v1/products?limit=12&page=2” } }

Si le front demande 500 000 produits, l’API plafonne à 100 par page (ou répond 400).

# Cas 4

Le POST n’est pas idempotent : chaque nouvel essai crée un nouveau don et un nouveau débit. Prix : 60 € débités au lieu de 20 €, puis remboursements, frais bancaires et perte de confiance. Idempotence (clé Idempotency-Key).

*Correction :*

1. L’application génère un UUID par don et le renvoie identique à chaque nouvel essai : Idempotency-Key: 7f3a….

2. Au premier envoi, le serveur ne connaît pas la clé. Il l’enregistre, débite la carte, crée le don et stocke la réponse.

3. Au deuxième envoi, la clé est connue. Le serveur renvoie la réponse stockée, sans nouveau débit.

L’ordre est aussi en cause : le don est inséré avant le débit. Si le débit échoue, la cagnotte affiche 20 € qui n’existent pas. Il faut créer le don en pending, débiter, puis le passer en paid (ou tout faire dans une transaction).

# Cas 5

L’API renvoie tout l’objet de la base, alors que l’écran n’a besoin que de 2 champs. Sécurité : adresse personnelle (harcèlement), IBAN, numéro de permis et hash de mot de passe (cassable hors ligne). Sanction RGPD possible jusqu’à 4 % du chiffre d’affaires. Exposer le minimum : un DTO ou une liste blanche de champs.

*Correction :*

id, firstName, rating, phone, homeAddress, iban, licenseNumber, passwordHash

« Le front ne les affiche pas » : n’importe qui lit la réponse JSON avec les outils du navigateur ou curl. Le front n’est pas une protection.

# Cas 6

L’API, ouverte et sans limite, relaie chaque appel vers un fournisseur payant. Prix : 1 appel/s × 0,002 € = 173 € par jour et par visiteur. Avec 100 visiteurs, 17 000 € par jour. Limitation de débit (rate limiting), authentification et cache.

*Correction :*

- *Qui est compté :* une clé d’API par partenaire (inscription gratuite).

- *Quelle limite :* par exemple 60 requêtes/min et 10 000 par jour.

- *Quand elle est dépassée :* 429 Too Many Requests avec Retry-After: 30 et les en-têtes X-RateLimit-*.

Limite par IP : les 800 étudiants partagent un seul quota et se retrouvent bloqués, c’est un faux positif. Il vaut mieux compter par clé ou par utilisateur.

La météo de Lyon ne change pas chaque seconde : on met chaque ville en cache 10 min (Cache-Control: max-age=600). On fait alors au plus 6 appels fournisseur par heure et par ville, quel que soit le trafic.

# Cas 7

Ajout de currency

→ Une ancienne appli ignore le champ.

balance → availableBalance

→ Oui. L’ancienne appli lit balance, qui vaut maintenant undefined : le solde est vide.

Suppression de iban

→ Oui. L’écran RIB plante ou reste vide.

reason obligatoire

→ Oui. Les anciennes applis reçoivent 400 : plus aucun virement possible.

Nouvelle route /cards

→ Non. Rien d’existant ne change.

*Dégâts :* 4 000 appels au support, des virements bloqués et une image de marque abîmée. *Principe :* versionnage et rétrocompatibilité.

*Correction :*

- *Dans la v1 :* les lignes 1 et 5, availableBalance ajouté à côté de balance, et reason facultatif.

- *Dans la v2 :* le renommage, la suppression d’iban et reason obligatoire.

- *La v1 :* elle reste maintenue, marquée dépréciée (en-têtes Deprecation et Sunset), avec environ 12 mois de préavis et une mise à jour forcée de l’appli avant l’arrêt.

- *Ligne 2 sans rien casser :* on ajoute availableBalance et on garde balance avec la même valeur, marqué déprécié.

# Cas 8


Un contrat oral et flou, modifié sans prévenir la personne qui l’utilise. Trois semaines de front à reprendre, et 2490 € et « Invalid Date » sur tous les écrans. Contrat d’API écrit d’abord (spécification OpenAPI) et documentation.

*Correction :* une spécification OpenAPI de GET /v1/orders/{id}, validée par les deux le premier jour. Elle contient :

- les noms des champs ;

- les types et les unités : amountCents (entier, en centimes), currency (« EUR »), createdAt (chaîne ISO 8601) ;

- un exemple de réponse ;

- les erreurs possibles ;

- un journal des modifications partagé.

*Les malentendus :*

1. Le nom des champs : price contre amount_cents.

2. L’unité : des euros contre des centimes.

3. Le format de date : un timestamp Unix contre une date lisible.

4. La devise, jamais précisée.

5. Le renommage annoncé à Karim au lieu de Sarah.

6. Un « en gros » accepté comme spécification.

# Cas 9

Le test vérifie seulement le code 200, jamais le montant. Prix : 4,50 € perdus par commande de 50 €. Sur 1 000 commandes par mois, environ 9 000 € perdus en deux mois. Un test doit vérifier le résultat métier (le corps de la réponse), pas seulement le statut.

*Correction :*

test('remise de 10 % sur un panier de 50 €', async () => {

// panier 7 = 50,00 € (fixture)

const res = await api.post('/v1/carts/7/checkout', { promoCode: 'BIENVENUE10' });

expect(res.status).toBe(200);

expect(res.body.totalCents).toBe(4500);

});

Deux autres cas à tester :

- un code invalide ou expiré : 422 et un total inchangé ;

- le même code envoyé deux fois : la remise n’est appliquée qu’une fois.

# Cas 10

1. Aucune authentification ni autorisation : n’importe qui lit les commandes de n’importe qui (IDOR). Sécurité

2. Tout l’objet user est renvoyé (hash, adresse…). Exposer le minimum

3. Un id inconnu fait planter la route au lieu de renvoyer 404. Codes de statut et gestion d’erreurs

4. Pas de pagination sur orders. Scalabilité

5. L’id n’est pas validé. Validation des entrées

6. Un verbe dans l’URL et l’id dans la query string. Nommage REST

7. Pas de version (/v1). Versionnage

*Id inexistant, ligne par ligne :*

1. findById renvoie null.

2. user.id lève un TypeError.

3. Avec Express 4, l’erreur asynchrone n’est pas attrapée : la requête reste en attente jusqu’au timeout (ou renvoie une erreur 500 générique).

4. On aurait dû répondre 404.

*Classement :* de 1 à 7, dans l’ordre du tableau. Les fuites de données (1 et 2) touchent tous les clients et ont des conséquences légales. Le plantage (3) touche la disponibilité. La pagination (4) devient un problème quand le volume grandit.

*Correction :*

app.get('/v1/users/:id/orders', requireAuth, async (req, res) => {

const id = Number(req.params.id);

if (!Number.isInteger(id)) return res.status(400).json({ code: 'INVALID_ID' });

if (req.user.id !== id && !req.user.isAdmin) return res.status(403).json({ code: 'FORBIDDEN' });

const user = await db.users.findById(id);

if (!user) return res.status(404).json({ code: 'USER_NOT_FOUND' });

const limit = Math.min(Number(req.query.limit) || 20, 100);

const orders = await db.orders.find({ userId: id }, { limit });

res.json({ data: orders });

});

javascript

const page = Math.max(Number(req.query.page) || 1, 1);

const orders = await db.orders.find({ userId: id }, { limit, skip: (page - 1) * limit });

res.json({

user: { id: user.id, firstName: user.firstName },

data: orders.map(o => ({ id: o.id, totalCents: o.totalCents, createdAt: o.createdAt })),

pagination: { page, limit }

});

