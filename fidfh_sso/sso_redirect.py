"""Envoie un visiteur vers le fournisseur d'identité, sans passer par la page
de connexion.

frappe n'est importé que dans les fonctions qui en ont besoin : les fonctions de
décision, elles, se testent sans bench.
"""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Pages d'où un visiteur part directement vers le fournisseur. Un réglage de
# site « sso_redirect_paths » (liste) les remplace ; une liste vide les retire
# toutes : la page de connexion de Frappe sert alors, avec son bouton.
DEFAULT_REDIRECT_PATHS = ("/login", "/")
# Jamais redirigées, quoi que dise le réglage.
NEVER_REDIRECT_PREFIXES = ("/api", "/assets", "/.well-known")
# Paramètre qui laisse la page s'afficher.
BYPASS_PARAM = "no_sso"
# Adresse du retour depuis le fournisseur, pour un provider donné.
REDIRECT_URI_PATH = "/api/method/frappe.integrations.oauth2_logins.login_via_{provider}"
ALLOWED_SCHEMES = ("http", "https")

# Réglage de site « sso_redirect_all » : toute page demandée en lecture par un
# visiteur part vers le fournisseur. Restent seuls ouverts les chemins
# techniques (DEFAULT_OPEN_PREFIXES) et ceux que le site déclare ouverts
# (« sso_open_paths » : un lien d'invité, une page de présentation).
ALL_SETTING = "sso_redirect_all"
OPEN_SETTING = "sso_open_paths"
# Ressources, API, découverte, fichiers, socket, agent de service : d'aucune page.
DEFAULT_OPEN_PREFIXES = (
	"/assets",
	"/api",
	"/.well-known",
	"/files",
	"/socket.io",
	"/service-worker.js",
)

# Cookie de courte durée posé après une déconnexion. Sa valeur dit où l'on en
# est : « 1 », le site vient de fermer sa session ; « 2 », le fournisseur a été
# prié de fermer la sienne.
LOGOUT_COOKIE = "fidfh_logged_out"
LOGOUT_JUST_OUT = "1"
LOGOUT_SESSION_ENDED = "2"
LOGOUT_GRACE = 60

# Cookie de courte durée posé au départ vers le fournisseur, puis une seconde
# fois à son retour. Un visiteur qui en porte un ne repart pas. Sans lui, un
# retour qui n'ouvre pas de session (cookie refusé par le navigateur)
# repartirait sans fin.
ATTEMPT_COOKIE = "fidfh_sso_attempt"
ATTEMPT_GRACE = 60
RETURN_GRACE = 30

# Réglage de site « sso_logout_end_session » : à la déconnexion, la session du
# fournisseur se ferme aussi (end_session_url).
END_SESSION_SETTING = "sso_logout_end_session"
END_SESSION_PATH = "/protocol/openid-connect/logout"
# Page du site où revenir après la déconnexion du fournisseur.
LOGOUT_RETURN_PATH = "/login"
REDIRECT_CODES = (301, 302, 303, 307, 308)


def normalize_path(path: str) -> str:
	"""Chemin sans barre finale ; la racine reste « / »."""
	path = (path or "").rstrip("/")
	return path or "/"


def wants_bypass(value) -> bool:
	"""Vrai sauf pour un paramètre absent ou faux (« 0 », « false »)."""
	return value not in (None, "", "0", "false")


def is_open(path: str, prefixes) -> bool:
	"""Le chemin est-il l'un de ces préfixes, ou un de leurs descendants ?"""
	return any(path == prefix or path.startswith(prefix + "/") for prefix in prefixes)


def should_redirect(
	*,
	path: str,
	method: str,
	is_guest: bool,
	bypass: bool,
	guarded: bool,
	paths,
	open_prefixes=(),
	redirect_all: bool = False,
) -> bool:
	"""Dit si une requête doit partir vers le fournisseur.

	Une page demandée en lecture par un visiteur, sans cookie de garde. Ni les
	API, ni les assets, ni les fichiers connus, ni les écritures, ni les
	utilisateurs connectés ne sont touchés.

	Sans « redirect_all », seules les pages listées (« paths ») partent, et le
	paramètre de contournement laisse celle-ci s'afficher. Avec lui, toute page
	part, sauf un chemin ouvert (« open_prefixes ») ; le paramètre de
	contournement ne garde alors que la page de connexion, qui n'offre qu'un
	bouton vers le fournisseur.
	"""
	path = normalize_path(path)
	if path.startswith(NEVER_REDIRECT_PREFIXES) or method not in ("GET", "HEAD"):
		return False
	if not is_guest or guarded:
		return False
	if redirect_all:
		return not is_open(path, open_prefixes) and not (bypass and path == "/login")
	if path not in paths:
		return False
	return not bypass


def should_end_session(
	*,
	path: str,
	method: str,
	is_guest: bool,
	logged_out: str | None,
	enabled: bool,
	paths,
	open_prefixes=(),
	redirect_all: bool = False,
) -> bool:
	"""Dit si la demande doit partir fermer la session du fournisseur : la
	première page d'où un visiteur part vers lui, dans la minute qui suit une
	déconnexion du site, quand le site le demande (« sso_logout_end_session »).

	Le cookie de déconnexion vaut alors « 1 ». Au passage il passe à « 2 » :
	au retour du fournisseur, la page s'affiche, sans repartir — sinon tout
	repartirait sans fin tant que le fournisseur garde sa session.
	"""
	if not enabled or logged_out != LOGOUT_JUST_OUT:
		return False
	return should_redirect(
		path=path,
		method=method,
		is_guest=is_guest,
		bypass=False,
		guarded=False,
		paths=paths,
		open_prefixes=open_prefixes,
		redirect_all=redirect_all,
	)


def ensure_response_type(url: str) -> str:
	"""Ajoute « response_type=code » à une adresse d'autorisation qui en manque.

	Frappe ne le met que si la clé de connexion le prévoit dans « auth_url_data »
	(rauth n'en ajoute pas) ; Keycloak refuse une adresse sans lui.
	"""
	parts = urlsplit(url)
	pairs = parse_qsl(parts.query, keep_blank_values=True)
	if any(key == "response_type" for key, _ in pairs):
		return url
	return urlunsplit(parts._replace(query=urlencode([("response_type", "code"), *pairs])))


def redirect_paths() -> tuple[str, ...]:
	"""Pages d'où l'on part : le réglage du site « sso_redirect_paths » quand il
	est défini, même vide ; sinon /login et la page d'accueil."""
	import frappe

	if "sso_redirect_paths" in frappe.conf:
		return tuple(normalize_path(path) for path in frappe.conf.sso_redirect_paths)
	return DEFAULT_REDIRECT_PATHS


def redirect_all() -> bool:
	"""Le site renvoie-t-il le visiteur de toute page (« sso_redirect_all ») ?"""
	import frappe

	return bool(frappe.conf.get(ALL_SETTING))


def open_prefixes() -> tuple[str, ...]:
	"""Chemins laissés aux visiteurs : les chemins techniques, et ceux que le site
	déclare ouverts (« sso_open_paths »)."""
	import frappe

	declared = frappe.conf.get(OPEN_SETTING) or []
	if isinstance(declared, str):
		declared = [declared]
	return DEFAULT_OPEN_PREFIXES + tuple(normalize_path(path) for path in declared if isinstance(path, str))


def callback_path(provider: str) -> str:
	return REDIRECT_URI_PATH.format(provider=provider)


def get_provider():
	"""Nom du Social Login Key visé : réglage du site sso_provider, sinon celui
	que déclare l'app dans hooks.py."""
	import frappe

	provider = frappe.conf.get("sso_provider") or frappe.get_hooks("sso_provider")
	if isinstance(provider, str):
		return provider
	return provider[-1] if provider else None


def get_authorize_url(provider, redirect_to) -> str | None:
	"""Adresse d'autorisation du fournisseur, comme celle du bouton de la page
	de connexion, ou None si elle ne peut pas être construite : la page
	classique sert alors de repli."""
	import frappe
	from frappe.utils.oauth import get_oauth2_authorize_url
	from frappe.www.login import sanitize_redirect

	if not provider or not frappe.db.get_value("Social Login Key", provider, "enable_social_login"):
		return None

	# Même garde-fou que la page de connexion : la cible reste sur ce site.
	redirect_to = sanitize_redirect(redirect_to)
	try:
		target = get_oauth2_authorize_url(provider, redirect_to)
	except (KeyError, TypeError, ValueError):
		return None
	if urlsplit(target).scheme not in ALLOWED_SCHEMES:
		return None
	return ensure_response_type(target)


def redirect_to_sso():
	"""Hook before_request : un visiteur qui demande /login ou la page d'accueil
	part directement vers le fournisseur d'identité ; avec « sso_redirect_all »,
	toute page à l'exception des chemins ouverts, et il revient à la page demandée.

	La page s'affiche quand même avec « ?no_sso=1 », dans la minute qui suit une
	déconnexion, et à la sortie d'une tentative de connexion (avec
	« sso_redirect_all », le paramètre ne garde que la page de connexion). Si le
	fournisseur n'est pas configuré ou désactivé, il ne se passe rien.

	Dans la minute qui suit une déconnexion, si le site demande la fin de la
	session du fournisseur (« sso_logout_end_session »), la première page d'où
	l'on part vers lui y envoie le navigateur une fois (should_end_session) :
	Frappe répond à la déconnexion par un objet, sans renvoi — c'est la page
	suivante, celle de connexion, qui mène au fournisseur.

	Toujours un 302, jamais un 301 : un 301 reste dans le cache du navigateur.
	"""
	import frappe
	from werkzeug.exceptions import HTTPException
	from werkzeug.wrappers import Response

	request = frappe.request
	tout = redirect_all()
	if should_end_session(
		path=request.path,
		method=request.method,
		is_guest=frappe.session.user == "Guest",
		logged_out=request.cookies.get(LOGOUT_COOKIE),
		enabled=bool(frappe.conf.get(END_SESSION_SETTING)),
		paths=redirect_paths(),
		open_prefixes=open_prefixes() if tout else (),
		redirect_all=tout,
	):
		target = end_session_target(frappe.utils.get_url(LOGOUT_RETURN_PATH))
		if target:
			response = Response(status=302, headers={"Location": target})
			set_short_cookie(response, request, LOGOUT_COOKIE, LOGOUT_GRACE, value=LOGOUT_SESSION_ENDED)
			raise HTTPException(response=response)

	if not should_redirect(
		path=request.path,
		method=request.method,
		is_guest=frappe.session.user == "Guest",
		bypass=wants_bypass(request.args.get(BYPASS_PARAM)),
		guarded=bool(request.cookies.get(LOGOUT_COOKIE) or request.cookies.get(ATTEMPT_COOKIE)),
		paths=redirect_paths(),
		open_prefixes=open_prefixes() if tout else (),
		redirect_all=tout,
	):
		return

	# La page demandée, pour y revenir après la connexion.
	target = get_authorize_url(
		provider=get_provider(),
		redirect_to=request.args.get("redirect-to") or (request.path if tout else None),
	)
	if target:
		response = Response(status=302, headers={"Location": target})
		set_short_cookie(response, request, ATTEMPT_COOKIE, ATTEMPT_GRACE)
		# Une exception HTTP portant une réponse toute faite, que Frappe renvoie
		# telle quelle. `frappe.Redirect` ne convient pas : hors du rendu d'une
		# page, elle devient une page d'erreur, sans en-tête Location.
		raise HTTPException(response=response)


def note_logout():
	"""Hook on_logout : la requête en cours déconnecte l'utilisateur."""
	import frappe

	frappe.local.flags.fidfh_logout = True


def end_session_url(issuer: str, client_id: str, return_to: str) -> str:
	"""Adresse qui ferme la session du fournisseur, puis revient au site
	(RP-Initiated Logout ; documentation Keycloak, « OIDC Logout »).

	Frappe ne garde pas le jeton d'identité que réclame Keycloak pour fermer la
	session sans confirmation : le fournisseur demande donc un clic (« Logout »)
	quand une session existe, et rend la main aussitôt sinon. « client_id » lui
	permet de vérifier l'adresse de retour, qu'il refuse pour un autre site.
	"""
	issuer = (issuer or "").strip().rstrip("/")
	if not issuer or urlsplit(issuer).scheme not in ALLOWED_SCHEMES:
		raise ValueError("adresse du fournisseur absente, ou non http(s)")
	if not (client_id or "").strip():
		raise ValueError("identifiant du client absent")
	if not return_to or urlsplit(return_to).scheme not in ALLOWED_SCHEMES:
		raise ValueError("adresse de retour non http(s)")
	query = urlencode({"client_id": client_id.strip(), "post_logout_redirect_uri": return_to})
	return f"{issuer}{END_SESSION_PATH}?{query}"


def end_session_target(return_to: str) -> str | None:
	"""Adresse de déconnexion du fournisseur pour ce site, ou None si elle ne
	peut pas être construite (fournisseur absent, désactivé, sans adresse)."""
	import frappe

	provider = get_provider()
	if not provider or not frappe.db.get_value("Social Login Key", provider, "enable_social_login"):
		return None
	values = frappe.db.get_value("Social Login Key", provider, ["base_url", "client_id"])
	try:
		return end_session_url(values[0], values[1], return_to)
	except (TypeError, ValueError):
		return None


def mark_on_response(response, request):
	"""Hook after_request : pose les cookies de garde, après une déconnexion et
	au retour du fournisseur ; une réponse de déconnexion qui renvoie ailleurs
	mène à la sienne quand le site le demande (« sso_logout_end_session »)."""
	import frappe

	if frappe.local.flags.fidfh_logout:
		set_short_cookie(response, request, LOGOUT_COOKIE, LOGOUT_GRACE)
		# La session du site est fermée ; celle du fournisseur, non : un passage
		# sur le site au-delà de la minute rouvrirait une session sans mot de
		# passe. Frappe répond à la déconnexion par un objet, sans renvoi : la
		# page suivante part fermer celle-ci (redirect_to_sso). Une réponse qui
		# renvoie déjà ailleurs — une page du site — y part d'elle-même.
		if frappe.conf.get(END_SESSION_SETTING) and response.status_code in REDIRECT_CODES:
			target = end_session_target(frappe.utils.get_url(LOGOUT_RETURN_PATH))
			if target:
				response.headers["Location"] = target
				set_short_cookie(response, request, LOGOUT_COOKIE, LOGOUT_GRACE, value=LOGOUT_SESSION_ENDED)
	if normalize_path(request.path) == callback_path(get_provider()):
		set_short_cookie(response, request, ATTEMPT_COOKIE, RETURN_GRACE)


def set_short_cookie(response, request, name: str, max_age: int, value: str = LOGOUT_JUST_OUT):
	response.set_cookie(
		name,
		value,
		max_age=max_age,
		secure=request.scheme == "https",
		httponly=True,
		samesite="Lax",
	)
