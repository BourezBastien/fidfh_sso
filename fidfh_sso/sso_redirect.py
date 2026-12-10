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

# Cookie de courte durée posé après une déconnexion.
LOGOUT_COOKIE = "fidfh_logged_out"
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


def should_redirect(*, path: str, method: str, is_guest: bool, bypass: bool, guarded: bool, paths) -> bool:
	"""Dit si une requête doit partir vers le fournisseur.

	Une page listée, demandée en lecture par un visiteur, sans contournement et
	sans cookie de garde. Ni les API, ni les assets, ni les fichiers connus, ni
	les utilisateurs connectés ne sont touchés.
	"""
	path = normalize_path(path)
	if path.startswith(NEVER_REDIRECT_PREFIXES) or path not in paths:
		return False
	if method not in ("GET", "HEAD"):
		return False
	return is_guest and not bypass and not guarded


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
	part directement vers le fournisseur d'identité.

	La page s'affiche quand même avec « ?no_sso=1 », dans la minute qui suit une
	déconnexion, et à la sortie d'une tentative de connexion. Si le fournisseur
	n'est pas configuré ou désactivé, il ne se passe rien.

	Toujours un 302, jamais un 301 : un 301 reste dans le cache du navigateur.
	"""
	import frappe
	from werkzeug.exceptions import HTTPException
	from werkzeug.wrappers import Response

	request = frappe.request
	if not should_redirect(
		path=request.path,
		method=request.method,
		is_guest=frappe.session.user == "Guest",
		bypass=wants_bypass(request.args.get(BYPASS_PARAM)),
		guarded=bool(request.cookies.get(LOGOUT_COOKIE) or request.cookies.get(ATTEMPT_COOKIE)),
		paths=redirect_paths(),
	):
		return

	target = get_authorize_url(provider=get_provider(), redirect_to=request.args.get("redirect-to"))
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
	au retour du fournisseur ; à la déconnexion, renvoie vers celle du
	fournisseur quand le site le demande (« sso_logout_end_session »)."""
	import frappe

	if frappe.local.flags.fidfh_logout:
		set_short_cookie(response, request, LOGOUT_COOKIE, LOGOUT_GRACE)
		# La session du site est fermée ; celle du fournisseur, non : un passage
		# sur le site au-delà de la minute rouvrirait une session sans mot de
		# passe. Le navigateur part donc fermer celle-ci, puis revient.
		if frappe.conf.get(END_SESSION_SETTING) and response.status_code in REDIRECT_CODES:
			target = end_session_target(frappe.utils.get_url(LOGOUT_RETURN_PATH))
			if target:
				response.headers["Location"] = target
	if normalize_path(request.path) == callback_path(get_provider()):
		set_short_cookie(response, request, ATTEMPT_COOKIE, RETURN_GRACE)


def set_short_cookie(response, request, name: str, max_age: int):
	response.set_cookie(
		name,
		"1",
		max_age=max_age,
		secure=request.scheme == "https",
		httponly=True,
		samesite="Lax",
	)
