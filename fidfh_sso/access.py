"""Ferme le site aux comptes qui n'appartiennent à aucun groupe requis.

Le fournisseur d'identité sait connecter n'importe quel compte de son realm ;
un site, lui, ne s'adresse pas à tous. « sso_required_groups », dans
site_config.json, nomme les groupes qui ouvrent ce site :

    {"sso_required_groups": ["lms-student", "formations"]}

L'utilisateur doit en appartenir à au moins un, à chaque connexion. Sinon la
connexion est refusée : aucune session n'est ouverte, et il lit qu'il n'a pas
accès à cette application.

Sans ce réglage, quand une correspondance « sso_role_profiles » existe, ses
groupes sont les groupes requis : ce sont déjà ceux qui donnent un rôle. Une
liste vide (« [] ») déclare au contraire que tout compte du realm entre.

La décision porte sur les groupes annoncés dans la réponse du fournisseur
(claim « groups », ou celui que nomme « sso_groups_claim »), et elle est
reprise à chaque connexion : un groupe retiré chez le fournisseur ferme le
site à la connexion suivante.

Les décisions se testent sans bench ; frappe n'est importé que dans le hook.
"""

# Ces comptes ne sont jamais refusés par ce chemin.
PROTECTED_USERS = ("Guest", "Administrator")
# Claim où le fournisseur annonce les groupes, quand le site n'en fixe pas.
DEFAULT_GROUPS_CLAIM = "groups"
# Clés de site_config.json.
REQUIRED_SETTING = "sso_required_groups"
PROFILES_SETTING = "sso_role_profiles"
GROUPS_CLAIM_SETTING = "sso_groups_claim"
REFUSAL = "Ce compte n'a pas accès à cette application."


def as_list(value) -> list[str]:
	"""Un claim lu comme une liste de chaînes ; un claim seul vaut une liste à un élément."""
	if isinstance(value, str):
		value = [value]
	return [item for item in (value or []) if isinstance(item, str)]


def groups_of(claims: dict, claim: str = DEFAULT_GROUPS_CLAIM) -> list[str]:
	"""Groupes annoncés dans la réponse du fournisseur."""
	return as_list((claims or {}).get(claim))


def required_groups(conf: dict) -> list[str]:
	"""Groupes exigés par le site : son réglage, sinon ceux de sa correspondance de rôles, sinon aucun."""
	if REQUIRED_SETTING in conf:
		return as_list(conf.get(REQUIRED_SETTING))
	mapping = conf.get(PROFILES_SETTING)
	if isinstance(mapping, dict):
		return [group for group in mapping if isinstance(group, str)]
	return []


def is_refused(groups, required) -> bool:
	"""Vrai quand des groupes sont exigés et que l'utilisateur n'en appartient à aucun."""
	return bool(required) and not set(as_list(groups)) & set(required)


def refuse_without_group(user: str, provider: str, claims: dict):
	"""Hook on_social_login, avant la synchronisation des rôles : refuse la connexion
	d'un compte sans groupe requis. L'exception arrête Frappe avant l'ouverture
	de la session."""
	import frappe

	from fidfh_sso.sso_redirect import get_provider

	if user in PROTECTED_USERS or provider != get_provider():
		return
	claim = frappe.conf.get(GROUPS_CLAIM_SETTING) or DEFAULT_GROUPS_CLAIM
	if is_refused(groups_of(claims, claim), required_groups(frappe.conf)):
		frappe.throw(frappe._(REFUSAL), frappe.AuthenticationError)
