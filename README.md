# fidfh_sso

App Frappe d'un site qui ne se connecte que par Keycloak. Elle ne modifie aucune
ligne du code officiel et fait cinq choses :

1. Un visiteur qui demande `/login` ou la page d'accueil part directement vers
   Keycloak, sans cliquer sur « Login with Keycloak » ; le site peut demander
   que toute page en fasse autant.
2. Après chaque `bench migrate`, la clé de connexion et l'adresse publique du
   site reprennent la valeur de l'environnement du conteneur. Rien ne se corrige
   à la main dans Frappe, et l'URI de redirection ne porte ni `:8000` ni un
   ancien nom de domaine.
3. À chaque connexion, les groupes Keycloak de l'utilisateur deviennent ses
   Role Profile Frappe.
4. Un compte qui n'appartient à aucun groupe requis par le site ne se connecte
   pas.
5. Quand le site le demande, se déconnecter ferme aussi la session Keycloak.

Écrite et testée avec Frappe 16.64.0. Les références de code sont prises sur
cette version (branche `version-16`) : à les contrôler à chaque montée de
version.

## Installation

Sur un site :

```bash
bench --site <site> install-app fidfh_sso
```

Dans une image ou un bench, l'app s'ajoute comme les autres, par son dépôt Git.
Dans le `apps.json` d'une image dérivée de `frappe_docker` :

```json
{
  "url": "https://github.com/<organisation>/fidfh_sso",
  "branch": "main"
}
```

`bench get-app` la clone alors pendant le build. Elle n'a ni asset à construire
ni dépendance Python hors Frappe. Pour un dépôt privé, il faut donner à `bench`
un accès au dépôt pendant le build ; la maquette DMZ prend l'app dans un dossier
voisin, par un contexte de build nommé (voir son README).

Après une modification de `hooks.py` dans un bench en service :
`bench --site <site> clear-cache`. Frappe garde les hooks en cache.

## 1. Connexion directe vers Keycloak

| Demande | Réponse |
|---|---|
| `/`, `/login`, `/login?redirect-to=…`, en visiteur | 302 vers Keycloak ; au retour, le visiteur se retrouve sur la page demandée |
| `/login?no_sso=1` | la page de connexion de Frappe, avec son bouton Keycloak |
| `/`, `/login` dans la minute qui suit une déconnexion | la page demandée, sans repartir ; la première d'entre elles part une fois fermer la session Keycloak quand le site le demande (`sso_logout_end_session`) |
| `/`, `/login` au retour d'une tentative qui n'a pas ouvert de session | la page demandée, sans repartir |
| fournisseur absent ou désactivé | la page demandée |
| `/api/…`, `/assets/…`, `/.well-known/…` | sans changement, quel que soit le réglage |
| `/`, `/login` en étant connecté | sans changement |
| écriture (`POST`, `PUT`…) | sans changement |

Le paramètre `redirect-to` reçoit le même traitement que sur la page de
connexion : une cible sur un autre site est remplacée par `/desk`
(`sanitize_redirect`, `frappe/www/login.py:233`).

Tous les apps d'un même site partagent la page `/login` : LMS, Raven et le Desk
sont couverts par ce seul réglage.

**Tout le site derrière Keycloak.** Par défaut, seules `/` et `/login` partent :
une autre page demandée par un visiteur s'affiche, comme Frappe la sert aux
invités. Avec `"sso_redirect_all": true` dans `site_config.json`, toute page
demandée en lecture part vers Keycloak, et le visiteur revient à la page
demandée. Restent hors redirection :

- les chemins techniques `/assets`, `/api`, `/.well-known`, `/files`,
  `/socket.io` et `/service-worker.js` ;
- ceux que le site déclare ouverts, `"sso_open_paths": ["/meet"]` : un préfixe et
  ses descendants (un lien d'invité de visio, une page de présentation) ;
- les écritures (`POST`, `PUT`…), qui n'ouvrent de session par aucun moyen ;
- la page `/login` demandée avec `?no_sso=1` : elle n'offre qu'un bouton vers
  Keycloak. Sur toute autre page, le paramètre est sans effet.

**Pourquoi une app, et pas une règle du reverse proxy.** L'URL de départ n'est
pas fixe : Frappe y met un jeton `state` à usage unique, créé à chaque tentative
et vérifié au retour (`create_oauth_state` et `consume_oauth_state`,
`frappe/utils/oauth.py:98` et `:108`). Caddy ou Traefik ne peut donc rediriger
que vers une adresse qu'un serveur Frappe a calculée. Et
`/api/method/frappe.integrations.oauth2_logins.login_via_keycloak` n'en est pas
une : c'est l'adresse de **retour** depuis Keycloak, qui attend un `code` et un
`state` (`frappe/integrations/oauth2_logins.py:47`). Appelée seule, elle répond
417 (`frappe/utils/oauth.py:187` et `:251`).

**D'où viennent les pannes rencontrées.** Elles sont natives ; l'app les traite
à sa source.

| Symptôme | Cause dans Frappe | Ce que fait l'app |
|---|---|---|
| Keycloak : « Missing parameter: response_type » | rauth n'ajoute que `client_id` à l'adresse d'autorisation (`rauth/service.py:482`, 0.7.3) ; `response_type` vient du champ `auth_url_data` de la clé, vide par défaut | la clé réglée par l'app porte toujours `response_type=code` ; et l'adresse en reçoit un s'il en manque |
| URI de redirection avec `:8000` | `frappe.utils.get_url` ajoute le port du serveur hors mode production, et tombe sur `http://127.0.0.1:8000` sans en-tête de proxy | `SSO_SITE_URL` écrit `host_name`, que `get_url` met en premier ; un port y est refusé hors localhost |
| Redirection qui tourne en rond | `frappe.Redirect` est un 301, que le navigateur garde en cache ; et un retour de Keycloak sans session, ou une déconnexion avec Keycloak encore connecté, repart aussitôt | toujours un 302, jamais un 301 ; deux cookies de courte durée arrêtent le cycle |
| « Invalid Request » (417) au retour | state déjà consommé ou expiré, par exemple après un aller-retour en boucle | les cookies de garde évitent les allers-retours ; la page reste joignable par `?no_sso=1` |

**Pas de boucle.** L'app pose un cookie de 60 s au départ vers Keycloak, et le
repose pour 30 s au retour. Un visiteur qui le porte n'est plus renvoyé : si le
retour n'ouvre pas de session (cookie de session refusé par le navigateur), il
voit la page demandée au lieu de repartir. Un navigateur qui refuse tous les
cookies ne peut pas se connecter, de toute façon.

## 2. Clé de connexion et adresse du site

`fidfh_sso.setup_oidc` s'exécute après chaque `bench migrate` (hook
`after_migrate`). Il lit l'environnement du conteneur backend et règle le
`Social Login Key` nommé `keycloak` ainsi que `host_name`. Un migrate qui ne
change rien n'écrit rien.

> **Secrets et dépendances à fournir.** Ils manquent tous à un déploiement neuf.

| Variable d'environnement | Rôle |
|---|---|
| `SSO_ISSUER_URL` | **obligatoire.** Adresse du realm : `https://id.fidfh.org/realms/fidfh-public`. Sans elle, l'app ne fait rien. En https, sans barre finale |
| `SSO_CLIENT_ID` | **obligatoire.** Identifiant du client Keycloak, par ex. `frappe-dmz` |
| `SSO_CLIENT_SECRET` | **obligatoire, secret.** Secret de ce client. Il n'existe que dans l'environnement du conteneur backend : fichier `.env` en `0600` hors du dépôt, ou secret de l'orchestrateur. Jamais dans Git, jamais dans un `--build-arg` |
| `SSO_SITE_URL` | Adresse publique du site : `https://lms.fidfh.org`, sans port. Appliquée toujours quand elle est donnée ; sinon le site garde la sienne, et prend `https://<nom du site>` s'il n'en a pas |
| `SSO_SCOPE` | scope demandé ; sinon `openid profile email` |
| `SSO_SIGNUPS` | `Allow` (défaut : un compte est créé au premier login) ou `Deny` (comptes existants seulement) |
| `SSO_USER_ID_PROPERTY` | claim rangé dans la fiche de l'utilisateur au premier login ; sinon `preferred_username` |

Côté Keycloak, il faut :

- un client confidentiel (authentification du client activée), flux standard
  seul, avec pour URI de redirection valide
  `https://<site>/api/method/frappe.integrations.oauth2_logins.login_via_keycloak` ;
- le realm joignable à la même adresse `SSO_ISSUER_URL` par le navigateur **et**
  par le conteneur backend : Frappe l'emploie aux deux endroits.

Trois règles de Frappe en découlent :

- **Frappe reconnaît l'utilisateur par son e-mail**, et par rien d'autre
  (`frappe/utils/oauth.py:257`). Le compte existe dès qu'un utilisateur se
  connecte avec cet e-mail. Le realm doit donc garantir des adresses vérifiées
  et uniques.
- **La clé reprend le preset « Keycloak » de Frappe**
  (`frappe/integrations/doctype/social_login_key/social_login_key.py:229`),
  avec un scope qui demande aussi `profile` et `email` : Frappe lit ces claims
  dans la réponse du fournisseur. Son nom, `keycloak`, est forgé par Frappe à
  partir de « Keycloak » : c'est l'adresse du retour depuis Keycloak
  (`login_via_keycloak`) qui l'impose.
- **Le champ `client_secret` se lit par `get_password`.** Frappe range un mot de
  passe dans sa table `__Auth` et ne laisse dans le document qu'une suite
  d'étoiles (`frappe/model/document.py`, `_save_passwords`). C'est pourquoi un
  export du document, ou une copie faite à la main, ne restitue pas le secret :
  seul l'environnement le fait.

Un réglage absent ou mal formé arrête le migrate avec le nom de la variable.
Frappe garde la configuration d'un site en mémoire 60 s dans chaque processus
web : après un changement, relancer la pile.

## 3. Rôles issus de Keycloak

À chaque connexion par Keycloak, l'app lit les groupes annoncés dans les claims
et attribue à l'utilisateur les Role Profile qui leur correspondent.

La correspondance se règle dans `site_config.json` :

```json
{
  "sso_role_profiles": {
    "lms-student": "FIDFH Student",
    "lms-staff": "FIDFH Staff"
  }
}
```

Chaque ligne lie un groupe Keycloak au nom d'un Role Profile Frappe. Les Role
Profile se créent dans Frappe, avec leurs rôles. L'app n'en crée jamais.

| Situation | Effet |
|---|---|
| L'utilisateur appartient à des groupes de la correspondance | il reçoit les Role Profile correspondants |
| Il appartient à plusieurs groupes | il reçoit leurs Role Profile, et l'union de leurs rôles |
| Il a perdu un groupe | le Role Profile correspondant lui est retiré à la connexion suivante, avec les rôles qu'il donnait |
| Il n'appartient à aucun groupe de la correspondance | il n'en reçoit aucun ; s'il n'en avait pas, rien ne change |
| Un Role Profile nommé dans la correspondance n'existe pas | il est ignoré, et signalé dans les journaux |
| Un Role Profile lui a été attribué à la main dans Frappe | il le garde : seuls ceux que la correspondance peut donner sont gérés |
| Aucune correspondance n'est configurée | l'app ne touche pas aux rôles |

Trois règles de Frappe et de Keycloak en découlent :

- **Un Role Profile est exhaustif.** Dès qu'un utilisateur a des Role Profile,
  ses rôles sont l'union des leurs, et rien d'autre : Frappe les recalcule à
  chaque enregistrement (`User.populate_role_profile_roles`,
  `frappe/core/doctype/user/user.py:287`). Un rôle donné par ailleurs
  disparaît alors. Un Role Profile doit donc contenir tout ce dont
  l'utilisateur a besoin, par exemple `LMS Student` pour LMS et `Raven User`
  pour Raven.
- **Un compte sans aucun Role Profile garde ses rôles.** Frappe ne les touche
  que s'il en a. Le rôle par défaut du portail (`Portal Settings`), que LMS
  règle sur `LMS Student`, revient donc pour qui n'a pas de Role Profile, et
  disparaît pour qui en a un. Pour que Keycloak soit la seule source des rôles,
  vider ce réglage par défaut.
- **Keycloak doit annoncer les groupes.** Frappe lit la réponse de userinfo
  (`get_info_via_oauth`, `frappe/utils/oauth.py:223`). Sur le client, ajouter
  un mapper « Group Membership » nommé `groups`, avec « Add to userinfo »
  coché. Décocher « Full path », ou écrire les chemins complets dans la
  correspondance.

Pour lire les groupes dans un autre claim : `"sso_groups_claim": "roles"` dans
`site_config.json`.

Un échec de la mise à jour n'empêche pas la connexion. Il laisse en vigueur
les rôles de la connexion précédente, et s'inscrit dans les journaux du
conteneur (`Role Profiles of … not updated`) : ils sont à surveiller.

## Réglages

| Clé de `site_config.json` | Rôle | Sinon |
|---|---|---|
| `sso_provider` | nom du `Social Login Key` visé | `keycloak`, déclaré dans `hooks.py` |
| `sso_redirect_paths` | pages d'où un visiteur part vers Keycloak. Une liste vide les retire toutes | `/login` et `/` |
| `sso_redirect_all` | toute page d'un visiteur part vers Keycloak, hors chemins techniques et ouverts | faux |
| `sso_open_paths` | chemins laissés aux visiteurs avec `sso_redirect_all` (préfixes) | aucun |
| `sso_role_profiles` | correspondance groupe → Role Profile | aucune synchronisation |
| `sso_groups_claim` | claim qui annonce les groupes | `groups` |
| `sso_required_groups` | groupes qui ouvrent ce site (voir 4.) | ceux de la correspondance, sinon aucun |
| `sso_logout_end_session` | la déconnexion ferme aussi la session Keycloak | faux |

Frappe garde ces réglages en mémoire 60 s : après un changement,
`bench --site <site> clear-cache` puis relancer les processus web.

## 4. Comptes sans groupe requis

Keycloak sait connecter n'importe quel compte du realm ; un site, lui, ne
s'adresse pas à tous. `fidfh_sso.access` ferme le site à qui n'appartient à
aucun groupe requis, à chaque connexion : aucune session n'est ouverte, et la
connexion répond « Ce compte n'a pas accès à cette application. »

```json
{
  "sso_required_groups": ["lms-student", "formations"]
}
```

| Configuration du site | Groupes requis |
|---|---|
| `sso_required_groups` est présent | sa liste ; l'utilisateur doit appartenir à l'un d'eux |
| `sso_required_groups` vaut `[]` | aucun : tout compte du realm entre |
| absent, `sso_role_profiles` présent | les groupes de la correspondance : ce sont déjà ceux qui donnent un rôle |
| absents tous les deux | aucun : tout compte du realm entre |

Un groupe retiré dans Keycloak ferme donc le site à la connexion suivante. La
session déjà ouverte, elle, vit jusqu'à son terme : Keycloak ne prévient pas
Frappe. `Guest` et `Administrator` ne sont jamais refusés par ce chemin.

Le contrôle porte sur la réponse du fournisseur, pas sur le jeton d'identité :
Frappe ne le transmet pas aux hooks.

## La déconnexion

Frappe ferme sa propre session ; il ne prévient pas Keycloak, dont la session
reste ouverte. Sans garde, le passage sur `/` ou `/login` repartirait vers
Keycloak, qui renverrait un code sans redemander le mot de passe :
l'utilisateur serait reconnecté aussitôt.

L'app pose donc un cookie de 60 s à chaque déconnexion. Pendant ce délai, les
pages s'affichent pour un visiteur. Il faut cliquer sur le bouton pour
repartir.

**Fermer aussi la session Keycloak.** Avec `"sso_logout_end_session": true`
dans `site_config.json`, la première page demandée après la déconnexion part
une fois fermer la session Keycloak (`…/protocol/openid-connect/logout`, avec
l'identifiant du client et l'adresse de retour `/login`), puis Keycloak revient
au site. Frappe ne garde pas le jeton d'identité que Keycloak exige pour fermer
la session sans demande : quand une session existe, Keycloak montre sa page
« Logging out » et demande un clic sur « Logout » ; sans session, il revient
aussitôt. Sur un ordinateur partagé, c'est le seul réglage qui empêche la
personne suivante de rouvrir une session sans mot de passe.

Le passage a lieu sur la page suivante, pas sur la réponse de déconnexion :
Frappe répond à `POST /api/method/logout` par un objet, sans renvoi ; c'est le
navigateur qui va ensuite à `/login` (`frappe.logout`,
`frappe/public/js/frappe/utils/logout.js`), et cette page qui part vers
Keycloak. Le cookie de déconnexion passe alors de `1` à `2` : au retour,
`/login` s'affiche, sans repartir — sans cela, la page repartirait vers
Keycloak tant que sa session serait vivante. Une réponse de déconnexion qui
renvoie déjà ailleurs (une page du site) est menée de même à la déconnexion de
Keycloak. Avant la version 0.5.1, l'app ne traitait que ce second cas, que
Frappe ne produit plus : la session Keycloak restait ouverte.

Sans ce réglage, la limite reste : la session Keycloak n'est pas fermée. Tant
qu'elle vit (réglages du realm : 30 min d'inactivité par défaut), un passage
sur `/` ou `/login` au-delà de la minute, ou un clic sur le bouton, rouvre une
session sans mot de passe.

## Sortie de secours

- **Voir la page de connexion de Frappe** : `/login?no_sso=1` (avec
  `sso_redirect_all`, le paramètre ne sert qu'à cette page).
- **Couper le départ direct sur un site** :
  `bench --site <site> execute frappe.installer.update_site_config --kwargs '{"key": "sso_redirect_paths", "value": []}'`,
  puis `bench --site <site> clear-cache` et relancer les processus web. Pour le
  rétablir : `"value": ["/login", "/"]`.
- **Réactiver le mot de passe** (à faire en dernier recours, elle rétablit une
  seconde voie de connexion) : `disable_user_pass_login` et
  `login_with_email_link` dans les réglages système.

## Points d'extension de Frappe utilisés

| Hook | Rôle | Reçu par le hook |
|---|---|---|
| `before_request` | renvoie `/` et `/login` vers Keycloak ; après une déconnexion, une fois vers la déconnexion de Keycloak | rien : la requête est dans `frappe.request` |
| `after_request` | pose le cookie de garde au retour et après une déconnexion ; une réponse de déconnexion qui renvoie ailleurs mène à celle de Keycloak quand le site le demande | la réponse et la requête |
| `after_migrate` | règle la clé de connexion et `host_name` | rien : l'environnement du conteneur |
| `on_social_login` | refuse un compte sans groupe requis, puis attribue les Role Profile | `user`, `provider`, `claims` |
| `on_logout` | signale la déconnexion à `after_request` | rien |

Deux autres points ont été écartés :

- `on_session_creation` reçoit seulement `login_manager`, à chaque connexion
  quel qu'en soit le moyen (`frappe/auth.py:253`). Les claims n'y passent pas :
  ils sont donnés à `on_social_login` (`frappe/utils/oauth.py:277`).
- `website_redirects` ne redirige que sur un chemin fixe, sans condition. Il
  ne peut tenir compte de `no_sso=1`, d'un visiteur connecté ou d'un fournisseur
  désactivé.

Retirer l'app d'un site : `bench --site <site> uninstall-app fidfh_sso`.

## Tests

```bash
bash scripts/check.sh                        # sur le poste, avec Python 3 : compilation et règles, sans Frappe
SITE=<site de test> bash scripts/check.sh    # dans un bench de développement, où le dépôt est en entier
```

L'image de la maquette ne contient que le paquet, pas `scripts/`. Dans son
conteneur `backend`, ce sont les deux commandes que le script lance en
dernier :

```bash
bench --site <site> set-config allow_tests true
bench --site <site> run-tests --app fidfh_sso
```

Les tests du site créent puis suppriment leurs rôles, leurs Role Profile et
leurs utilisateurs. Ils touchent à la clé `keycloak` du site et la restituent
à la fin. `allow_tests` n'est à ouvrir que sur un site de test.
