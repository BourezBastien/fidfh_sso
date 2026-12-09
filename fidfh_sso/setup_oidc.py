"""Règle la connexion au fournisseur d'identité. Exécuté après chaque migrate,
il remet la clé de connexion et l'adresse publique du site à la valeur de
l'environnement du conteneur backend : rien ne se corrige à la main.

La clé reprend le preset « Keycloak » de Frappe
(frappe/integrations/doctype/social_login_key/social_login_key.py), à ceci
près que le scope demande aussi profile et email : Frappe lit ces claims dans
la réponse du fournisseur.

frappe n'est importé que dans les fonctions qui en ont besoin : les fonctions de
validation, elles, se testent sans bench.

Variables lues :

- ``SSO_ISSUER_URL`` : adresse du realm, par exemple
  ``https://id.fidfh.org/realms/fidfh-public``. Sans elle, rien n'est fait.
- ``SSO_CLIENT_ID``, ``SSO_CLIENT_SECRET`` : identifiant et secret du client,
  lus dans l'environnement du conteneur et nulle part ailleurs.
- ``SSO_SITE_URL`` : adresse publique du site, toujours appliquée quand elle est
  donnée. Sans elle, le site garde l'adresse qu'il a, et prend
  ``https://<nom du site>`` s'il n'en a pas.
- ``SSO_SCOPE`` : scope demandé ; sinon « openid profile email ».
- ``SSO_SIGNUPS`` : ``Allow`` (défaut) ou ``Deny``.
- ``SSO_USER_ID_PROPERTY`` : claim rangé dans la fiche de l'utilisateur au
  premier login ; sinon ``preferred_username``, comme le preset de Frappe. Il
  ne sert pas à reconnaître l'utilisateur : Frappe le reconnaît par son e-mail.
"""

import json
import os
from urllib.parse import urlparse

from fidfh_sso.sso_redirect import ALLOWED_SCHEMES, REDIRECT_URI_PATH

PROVIDER = "keycloak"
PROVIDER_NAME = "Keycloak"

ISSUER_VAR = "SSO_ISSUER_URL"
CLIENT_ID_VAR = "SSO_CLIENT_ID"
CLIENT_SECRET_VAR = "SSO_CLIENT_SECRET"
SITE_URL_VAR = "SSO_SITE_URL"
SCOPE_VAR = "SSO_SCOPE"
SIGNUPS_VAR = "SSO_SIGNUPS"
USER_ID_PROPERTY_VAR = "SSO_USER_ID_PROPERTY"
HOST_NAME_KEY = "host_name"

DEFAULT_SCOPE = "openid profile email"
DEFAULT_USER_ID_PROPERTY = "preferred_username"
RESPONSE_TYPE = "code"
ALLOWED_SIGNUPS = ("Allow", "Deny")


class SetupError(ValueError):
	"""Un réglage de l'environnement est absent ou mal formé."""


def is_local(host: str) -> bool:
	"""Nom réservé à la machine elle-même : la maquette y emploie http et un
	port, jamais un site en service."""
	return host == "localhost" or host.endswith(".localhost")


def _public_url(value: str, variable: str, allow_port: bool) -> str:
	"""Adresse absolue en https, sans barre finale, sauf sur localhost. Un port
	n'y est admis que sur localhost : Frappe le recopierait dans l'URI de
	redirection, que Keycloak refuse, et dans toutes ses URL."""
	url = (value or "").strip().rstrip("/")
	parts = urlparse(url)
	if parts.scheme not in ALLOWED_SCHEMES or not parts.hostname:
		raise SetupError(f"{variable} : adresse http(s) attendue, reçue « {value} »")
	if parts.query or parts.fragment:
		raise SetupError(f"{variable} : ni requête ni fragment dans l'adresse")
	try:
		port = parts.port
	except ValueError:
		raise SetupError(f"{variable} : port invalide dans « {value} »")
	if not is_local(parts.hostname) and parts.scheme != "https":
		raise SetupError(f"{variable} : https exigé, hors de localhost")
	if not allow_port and port and not is_local(parts.hostname):
		raise SetupError(f"{variable} : pas de port dans l'adresse publique, reçue « {value} »")
	return url


def normalize_issuer(value: str, variable: str = ISSUER_VAR) -> str:
	"""Adresse du realm : https exigé, un port admis (Keycloak peut en avoir un
	en interne)."""
	return _public_url(value, variable, allow_port=True)


def site_url(value: str, site: str, variable: str = SITE_URL_VAR) -> str:
	"""Adresse publique du site : celle de l'environnement, sinon
	``https://<nom du site>``. Sans port, hors de localhost."""
	return _public_url(value or f"https://{site}", variable, allow_port=False)


def key_fields(
	*,
	issuer: str,
	client_id: str,
	client_secret: str,
	scope: str = "",
	signups: str = "",
	user_id_property: str = "",
) -> dict:
	"""Valeurs à donner au Social Login Key « keycloak ». Valide au passage les
	réglages.

	« auth_url_data » porte toujours ``response_type=code`` : Frappe ne le met
	pas de lui-même, et Keycloak refuse l'adresse sans lui.
	"""
	issuer = normalize_issuer(issuer)
	client_id = (client_id or "").strip()
	client_secret = (client_secret or "").strip()
	signups = (signups or "").strip() or "Allow"
	if not client_id:
		raise SetupError(f"{CLIENT_ID_VAR} : identifiant du client attendu")
	if not client_secret:
		raise SetupError(f"{CLIENT_SECRET_VAR} : secret du client attendu")
	if signups not in ALLOWED_SIGNUPS:
		raise SetupError(f"{SIGNUPS_VAR} : Allow ou Deny, reçu « {signups} »")

	return {
		"doctype": "Social Login Key",
		"provider_name": PROVIDER_NAME,
		"social_login_provider": PROVIDER_NAME,
		"enable_social_login": 1,
		"client_id": client_id,
		"client_secret": client_secret,
		"custom_base_url": 1,
		"base_url": issuer,
		"authorize_url": "/protocol/openid-connect/auth",
		"access_token_url": "/protocol/openid-connect/token",
		"api_endpoint": "/protocol/openid-connect/userinfo",
		"redirect_url": REDIRECT_URI_PATH.format(provider=PROVIDER),
		"user_id_property": (user_id_property or "").strip() or DEFAULT_USER_ID_PROPERTY,
		"auth_url_data": json.dumps({"response_type": RESPONSE_TYPE, "scope": scope.strip() or DEFAULT_SCOPE}),
		"sign_ups": signups,
	}


def read_settings(environ=None) -> dict | None:
	"""Réglages de l'environnement, validés ; None si l'app n'est pas configurée."""
	environ = os.environ if environ is None else environ
	issuer = (environ.get(ISSUER_VAR) or "").strip()
	if not issuer:
		return None
	return key_fields(
		issuer=issuer,
		client_id=environ.get(CLIENT_ID_VAR, ""),
		client_secret=environ.get(CLIENT_SECRET_VAR, ""),
		scope=environ.get(SCOPE_VAR, ""),
		signups=environ.get(SIGNUPS_VAR, ""),
		user_id_property=environ.get(USER_ID_PROPERTY_VAR, ""),
	)


def _current_value(doc, field: str):
	"""Valeur en clair d'un champ d'un document existant. Frappe garde un Password
	dans sa table __Auth et ne laisse dans le document qu'une suite d'étoiles de
	même longueur (frappe/model/document.py, _save_passwords) : le champ seul ne
	dit pas si le secret a changé, get_password si."""
	df = doc.meta.get_field(field)
	if df is not None and df.fieldtype == "Password" and not doc.is_new():
		return doc.get_password(field)
	return doc.get(field)


def sync_key(fields: dict) -> str:
	"""Crée ou remet à jour la clé de connexion « keycloak », dont le nom vient
	de son « provider_name ». Renvoie « created », « updated » ou « unchanged » :
	un migrate qui ne change rien n'écrit rien."""
	import frappe

	doc = (
		frappe.get_doc("Social Login Key", PROVIDER)
		if frappe.db.exists("Social Login Key", PROVIDER)
		else frappe.new_doc("Social Login Key")
	)
	was_new = doc.is_new()
	changed = False
	for field, value in fields.items():
		if _current_value(doc, field) != value:
			doc.set(field, value)
			changed = True
	if not changed and not was_new:
		return "unchanged"
	doc.save()
	return "created" if was_new else "updated"


def sync_host_name(url: str) -> str:
	"""Écrit host_name dans la configuration du site, s'il diffère. Frappe l'a
	en mémoire 60 s dans chaque processus web : un déploiement relance la pile."""
	import frappe

	if (frappe.conf.get(HOST_NAME_KEY) or "").strip() == url:
		return "unchanged"
	from frappe.installer import update_site_config

	update_site_config(HOST_NAME_KEY, url)
	frappe.conf[HOST_NAME_KEY] = url
	return "set"


def sync_site_url(value: str, site: str) -> tuple[str, str]:
	"""Adresse publique du site, et « set » ou « unchanged ». ``SSO_SITE_URL``
	l'emporte toujours ; sans elle, le site garde la sienne et ne prend
	``https://<nom du site>`` que s'il n'en a pas."""
	import frappe

	given = (value or "").strip()
	current = (frappe.conf.get(HOST_NAME_KEY) or "").strip()
	if not given and current:
		return current, "unchanged"
	url = site_url(given, site)
	return url, sync_host_name(url)


def setup() -> dict | None:
	"""Hook after_migrate. Ne fait rien sans ``SSO_ISSUER_URL`` ; s'arrête avec
	un message clair si le reste manque. Le secret ne figure pas dans le
	compte rendu."""
	import frappe

	fields = read_settings()
	if fields is None:
		return None
	host_name, host_name_status = sync_site_url(os.environ.get(SITE_URL_VAR, ""), frappe.local.site)
	return {
		"provider": PROVIDER,
		"issuer": fields["base_url"],
		"key": sync_key(fields),
		"host_name": host_name,
		"host_name_status": host_name_status,
	}
