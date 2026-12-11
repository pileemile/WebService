# Études de cas — Groupe : ..............

# Cas 1

1. Léa reçoit le bulletin 2088, celui d'un autre élève. La route ne vérifie pas que le bulletin lui appartient.
2. Elle vérifie que le jeton est valide et que le bulletin existe (404 sinon). Elle ne vérifie pas que Léa a le droit d'accéder à ce bulletin.
3. Quelques minutes : les ids se suivent, une simple boucle de 1 à 10 000 qui appelle la route récupère les bulletins de toute l'école.
4. On cherche le bulletin par id ET par propriétaire, et on renvoie 404 s'il n'est pas à elle. On renvoie 404 et pas 403, car un 403 confirmerait que le bulletin existe.

```js
const bulletin = await db.bulletins.findOne({ id: req.params.id, eleveId: req.user.id });
if (!bulletin) return res.status(404).end();
res.json(bulletin);
```

# Cas 2

1. Une attaque par force brute (ou credential stuffing) sur la connexion : 40 000 essais depuis la même adresse sans aucun blocage.
2. Le premier problème est qu'il n'y a aucune limite au nombre d'essais. Le second est que les messages et les codes d'erreur sont différents selon que le compte existe ou non (401 / 404).
3. Dans le premier cas, que le user existe mais que son mdp n'est pas bon. Dans le deuxième cas, que ce user n'existe pas. L'attaquant peut donc trier une liste d'e-mails et ne garder que les vrais comptes pour les attaquer.
4. Renvoyer la même réponse dans tous les cas, avec le même temps de réponse ; limiter le nombre d'essais par IP et par compte ; bloquer temporairement le compte ou ajouter un CAPTCHA après plusieurs échecs. La route renvoie alors 401 { "error": "E-mail ou mot de passe incorrect" }, et 429 Too Many Requests` quand la limite est dépassée.

# Cas 3

1. Elle découpe le jeton, décode la partie centrale en base64 et récupère l'id et le rôle. Elle ne vérifie pas la signature du jeton, donc n'importe quel contenu est accepté.
2. Il récupère son jeton dans le navigateur, décode la partie centrale, remplace "role": "membre" par "role": "coach", la réencode en base64, remet le jeton dans ses requêtes. Le serveur ne vérifie pas la signature, il le considère comme coach.
3. Il manque la date d'expiration (exp). Comme les jetons ne sont jamais renouvelés, un jeton volé reste valable pour toujours.
4. Vérifier que l'en-tête Authorization est présent, vérifier la signature avec la clé secrète du serveur et un algorithme imposé, vérifier que le jeton n'est pas expiré, puis relire l'utilisateur et son rôle en base. Si une vérification échoue, renvoyer 401.

```js
const contenu = jwt.verify(token, process.env.JWT_SECRET, { algorithms: ['HS256'] });
const user = await db.users.findById(contenu.sub);
if (!user) throw 401;
return { id: user.id, role: user.role };
```

# Cas 4

1. Elle a accès aux 12 000 adhérents de la salle, elle devrait avoir accès seulement aux 300 qui utilisent NutriApp.
2. Personne n'a donné son accord, même pas les 300 : c'est la salle qui a décidé seule. C'est un problème RGPD grave, car ce sont des données de santé, qui demandent un consentement explicite.
3. Il faut révoquer la clé tout de suite, regarder dans les logs ce qui a été lu, et prévenir la CNIL sous 72 h. Ce sont les 12 000 adhérents qui sont exposés, pas seulement les 300. Les 300 utilisateurs perdent tous le service en même temps tant qu'une nouvelle clé n'est pas en place.
4. Avec OAuth 2 : dans NutriApp, l'adhérent clique sur « Connecter ma salle », il se connecte sur le site de la salle, qui lui affiche « NutriApp souhaite accéder à vos données de santé », il clique Autoriser. NutriApp reçoit un jeton qui ne concerne que cet adhérent, seulement en lecture sur ses données de santé, pour une durée limitée, et que l'adhérent peut révoquer.

# Cas 5

1. Oui. Il trouve l'adresse de l'export dans le code du front, que tout le monde télécharge, et appelle directement la route avec son jeton de vendeur. La route ne vérifie que le jeton, donc elle lui renvoie tous les clients.
2. Le check admin est dans le front alors qu'il devrait être fait dans l'API, sur la route.
3. Dans le cas 1, l'utilisateur accède à l'objet d'un autre utilisateur du même niveau (autorisation horizontale). Ici, un vendeur accède à une fonction réservée aux admins (autorisation verticale).
4. Ajouter un middleware qui vérifie le rôle admin sur la route. Le vendeur reçoit 403 Forbidden. Idéalement, toutes les routes /admin sont refusées par défaut.

```js
app.get('/v1/admin/export-clients', verifierJeton, exigerRole('admin'), async (req, res) => {
  res.json(await db.clients.findAll());
});
// exigerRole renvoie 403 si req.user.role n'est pas dans la liste
```

# Cas 6

1. Le tarif "agent" n'est pas proposé dans la liste, le prix est à 0 et envoyé par le client, valide ne devrait pas être posté mais calculé par le serveur.
2. La liste n'existe que dans le front : l'attaquant envoie sa requête directement, sans passer par le formulaire. Et le serveur enregistre tout le corps de la requête sans rien valider.
3. Le client envoie seulement trajet et tarif. Le prix, la validité, le userId et l'id sont calculés par le serveur.
4. On ne garde que trajet et tarif, on vérifie que le tarif est dans la liste, et le serveur calcule le prix. Pour un tarif inconnu, on renvoie 400 Bad Request.

```js
const TARIFS = { plein: 1, jeune: 0.7, senior: 0.6 };
const { trajet, tarif } = req.body;
if (!(tarif in TARIFS)) return res.status(400).json({ error: 'Tarif invalide' });
const t = await db.trajets.findById(trajet);
const billet = await db.billets.insert({ trajet, tarif, prix: t.prixBase * TARIFS[tarif], valide: false, userId: req.user.id });
res.status(201).json(billet);
```

# Cas 7

1. SELECT * FROM livres WHERE titre LIKE '%harry%'
2. SELECT * FROM livres WHERE titre LIKE '%%' OR '1'='1%'. La base renvoie tous les livres : l'apostrophe ferme la chaîne et la suite est exécutée comme du SQL.
3. Oui, on peut injecter un UNION SELECT sur la table adherents (par exemple %' UNION SELECT id, email, mot_de_passe, nom FROM adherents --) pour récupérer leurs données dans les résultats de recherche. Et la route n'est pas protégée, donc n'importe qui peut le faire.
4. Utiliser une requête paramétrée. Avec un ORM on est protégé pour les requêtes normales, mais pas d'office : si on écrit une requête brute en concaténant des chaînes, la faille revient.

```js
db.query("SELECT id, titre, auteur FROM livres WHERE titre LIKE ?", ['%' + req.query.q + '%']);
```

# Cas 8

1. Oui, elle est visible dans l'historique des commits, avec git show 7be0d13:config.js. N'importe qui peut cloner le dépôt public et la lire.
2. Le mot de passe de la base est admin123, un mot de passe trop faible, facile à deviner.
3. Révoquer la clé chez le fournisseur et en générer une nouvelle, et changer le mot de passe de la base. Ensuite seulement, nettoyer l'historique et ajouter un .gitignore.
4. Dans le cas le plus simple, dans un .env qui n'est pas versionné (dans le .gitignore), ou dans un vault.

# Cas 9

1. Ligne 2 : jwt.decode ne vérifie pas le jeton, on peut en forger un. Lignes 4 à 6 et 9 : SQL concaténé, donc injection possible dans les noms, les valeurs et l'id. Ligne 6 : l'id vient du body, on peut modifier n'importe quel utilisateur. Lignes 4-5 : tous les champs sont acceptés, on peut se mettre role='admin'. Ligne 8 : le secret JWT et le user sont écrits dans les logs, quiconque lit les logs peut signer des jetons. Ligne 9 : SELECT * renvoie tout, y compris le hash du mot de passe. Défauts du bloc 1 : verbe dans l'URL avec POST (/api/updateUser au lieu de PATCH /api/v1/users/me), pas de versionnement, pas de validation ni de gestion d'erreurs.
2. L'injection SQL, car la route n'a aucune authentification : n'importe qui peut lire, modifier ou effacer toute la base en une requête.
3. Route réécrite :

```js
const CHAMPS = ['nom', 'prenom', 'bio'];

app.patch('/api/v1/users/me', verifierJeton, async (req, res) => {
  const maj = {};
  for (const [nom, valeur] of Object.entries(req.body)) {
    if (!CHAMPS.includes(nom) || typeof valeur !== 'string') return res.status(400).end();
    maj[nom] = valeur;
  }
  try {
    const set = Object.keys(maj).map(n => n + ' = ?').join(', ');
    await db.query('UPDATE users SET ' + set + ' WHERE id = ?', [...Object.values(maj), req.user.id]);
    const [user] = await db.query('SELECT id, nom, prenom, bio FROM users WHERE id = ?', [req.user.id]);
    res.json(user);
  } catch (e) {
    res.status(500).end();
  }
});
```

4. Vérifier le jeton avec jwt.verify, prendre l'id de l'utilisateur dans le jeton et jamais dans le body, utiliser uniquement des requêtes paramétrées, accepter seulement une liste de champs autorisés, ne jamais logger de secret ni de mot de passe, ne pas faire de SELECT *, respecter les conventions REST et renvoyer les bons codes d'erreur.
