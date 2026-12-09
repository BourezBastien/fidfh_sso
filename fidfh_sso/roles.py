"""Attribue à chaque connexion les Role Profile Frappe qui correspondent aux
groupes de l'utilisateur chez le fournisseur d'identité."""

import frappe

from fidfh_sso.sso_redirect import get_provider

# Ces comptes ne reçoivent jamais de Role Profile par ce chemin.
PROTECTED_USERS = ("Guest", "Administrator")
# Claim où le fournisseur annonce les groupes, quand le site n'en fixe pas.
DEFAULT_GROUPS_CLAIM = "groups"
# Clés de site_config.json.
PROFILES_SETTING = "sso_role_profiles"
GROUPS_CLAIM_SETTING = "sso_groups_claim"


def sync_role_profiles(user: str, provider: str, claims: dict):
	"""Hook on_social_login : les groupes reçus du fournisseur deviennent les
	Role Profile de l'utilisateur.

	La correspondance est « sso_role_profiles » dans site_config.json :

	    {"sso_role_profiles": {"lms-student": "FIDFH Student"}}

	Elle ne gère que les Role Profile qui y figurent. Les autres, attribués à
	la main dans Frappe, restent. Un Role Profile qui n'existe pas dans le site
	est ignoré, et signalé dans les journaux.

	Un utilisateur qui a des Role Profile porte leurs rôles réunis, et rien
	d'autre : Frappe les recalcule à chaque enregistrement
	(User.populate_role_profile_roles). Un profil doit donc contenir tous les
	rôles nécessaires, y compris ceux qu'une app donne par défaut.
	"""
	if user in PROTECTED_USERS or provider != get_provider():
		return

	mapping = frappe.conf.get(PROFILES_SETTING)
	if not isinstance(mapping, dict) or not mapping:
		return

	try:
		apply_role_profiles(
			user,
			wanted=match_role_profiles(read_groups(claims), mapping),
			managed=set(mapping.values()),
		)
	except Exception:
		# Un échec ici ne doit pas empêcher la connexion. Il laisse en revanche
		# les rôles de la connexion précédente en vigueur : il doit se voir.
		frappe.logger("fidfh_sso").exception(f"Role Profiles of {user} not updated")


def read_groups(claims: dict) -> list[str]:
	"""Groupes annoncés par le fournisseur, lus dans le claim que fixe le site,
	sinon « groups »."""
	value = claims.get(frappe.conf.get(GROUPS_CLAIM_SETTING) or DEFAULT_GROUPS_CLAIM) or []
	if isinstance(value, str):
		value = [value]
	return [group for group in value if isinstance(group, str)]


def match_role_profiles(groups: list[str], mapping: dict) -> set[str]:
	"""Role Profile qui correspondent à des groupes, parmi ceux qui existent
	dans le site."""
	wanted = {mapping[group] for group in groups if group in mapping}
	missing = sorted(name for name in wanted if not frappe.db.exists("Role Profile", name))
	if missing:
		frappe.logger("fidfh_sso").warning(
			f"sso_role_profiles points to Role Profiles missing from this site: {', '.join(missing)}"
		)
	return wanted - set(missing)


def apply_role_profiles(user: str, wanted: set[str], managed: set[str]):
	"""Donne à l'utilisateur les Role Profile « wanted », et retire ceux qu'une
	connexion précédente avait donnés et que ne donnent plus ses groupes.

	« managed » nomme tous les Role Profile que la correspondance peut
	attribuer. Hors de lui, rien n'est touché.
	"""
	doc = frappe.get_doc("User", user)
	current = [row.role_profile for row in doc.role_profiles]
	if set(current) & managed == wanted:
		return

	# Les Role Profile attribués à la main viennent en premier ; l'ordre n'a
	# d'effet que sur l'affichage.
	kept = [name for name in current if name not in managed]
	doc.role_profiles = []
	for name in dict.fromkeys(kept + sorted(wanted)):
		doc.append("role_profiles", {"role_profile": name})

	lost = roles_of(set(current) & managed - wanted) if not (wanted or kept) else set()
	if lost:
		# Sans aucun Role Profile, Frappe laisse la table des rôles en l'état.
		# On retire soi-même ce que les profils retirés donnaient.
		doc.roles = [row for row in doc.roles if row.role not in lost]

	doc.flags.ignore_permissions = True
	doc.save()


def roles_of(profiles: set[str]) -> set[str]:
	roles = set()
	for name in profiles:
		roles.update(row.role for row in frappe.get_cached_doc("Role Profile", name).roles)
	return roles
