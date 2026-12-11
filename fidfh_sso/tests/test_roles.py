import frappe
from frappe.tests.utils import FrappeTestCase

from fidfh_sso import roles

PROFILE = "FIDFH Test Profile"
OTHER_PROFILE = "FIDFH Other Profile"
# Hors de la correspondance : attribué à la main, jamais par un groupe.
HANDMADE_PROFILE = "FIDFH Handmade Profile"
MAPPING = {
	"group-a": PROFILE,
	"group-b": OTHER_PROFILE,
	"group-c": "FIDFH Missing Profile",
}


class TestRoleProfiles(FrappeTestCase):
	"""Les rôles et les Role Profile durent le temps de la classe, chaque test
	reçoit un utilisateur neuf. Le lanceur de Frappe ne remet pas la base à zéro
	entre deux méthodes ; chaque document créé ici est supprimé par la suite.
	"""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.role = cls.insert("Role", role_name="FIDFH Test Role", desk_access=0).name
		cls.other_role = cls.insert("Role", role_name="FIDFH Other Role", desk_access=0).name
		cls.handmade_role = cls.insert("Role", role_name="FIDFH Handmade Role", desk_access=0).name
		cls.insert("Role Profile", role_profile=PROFILE, roles=[{"role": cls.role}])
		cls.insert("Role Profile", role_profile=OTHER_PROFILE, roles=[{"role": cls.other_role}])
		cls.insert(
			"Role Profile", role_profile=HANDMADE_PROFILE, roles=[{"role": cls.handmade_role}]
		)

	@classmethod
	def insert(cls, doctype, **values):
		doc = frappe.get_doc({"doctype": doctype, **values}).insert()
		# Les nettoyages s'exécutent en ordre inverse : les Role Profile avant
		# les rôles.
		cls.addClassCleanup(frappe.delete_doc, doctype, doc.name, force=1)
		return doc

	def setUp(self):
		frappe.set_user("Administrator")
		# Les réglages de l'app sont retirés : chaque test pose ceux qu'il éprouve,
		# quel que soit le site qui porte les tests.
		self.saved_mapping = {
			key: frappe.conf.pop(key, None)
			for key in (roles.PROFILES_SETTING, roles.GROUPS_CLAIM_SETTING, "sso_provider")
		}
		frappe.conf[roles.PROFILES_SETTING] = MAPPING
		self.addCleanup(self.restore_mapping)

		self.user = f"fidfh-sso-{frappe.generate_hash(5).lower()}@example.org"
		self.insert("User", email=self.user, first_name="FIDFH", send_welcome_email=0)
		self.addCleanup(frappe.delete_doc, "User", self.user, force=1)

	def restore_mapping(self):
		for key, value in self.saved_mapping.items():
			frappe.conf.pop(key, None)
			if value is not None:
				frappe.conf[key] = value

	def sync(self, groups, user=None, provider="keycloak"):
		roles.sync_role_profiles(user or self.user, provider, {"groups": groups})

	def give_by_hand(self, profile):
		user = frappe.get_doc("User", self.user)
		user.append("role_profiles", {"role_profile": profile})
		user.save()

	def profiles_of(self, user=None):
		doc = frappe.get_doc("User", user or self.user)
		return sorted(row.role_profile for row in doc.role_profiles)

	def roles_of(self, user=None):
		# « Guest » et « All » sont des rôles que Frappe ajoute à tout compte.
		return set(frappe.get_roles(user or self.user)) - {"Guest", "All"}

	def test_reads_groups(self):
		self.assertEqual(roles.read_groups({"groups": ["a", "b"]}), ["a", "b"])
		self.assertEqual(roles.read_groups({"groups": "a"}), ["a"])
		self.assertEqual(roles.read_groups({}), [])
		self.assertEqual(roles.read_groups({"groups": ["a", 1, None]}), ["a"])

	def test_reads_groups_in_the_claim_of_the_site(self):
		self.assertEqual(roles.read_groups({"roles": ["a"], "groups": ["b"]}), ["b"])
		frappe.conf[roles.GROUPS_CLAIM_SETTING] = "roles"
		self.addCleanup(frappe.conf.pop, roles.GROUPS_CLAIM_SETTING, None)
		self.assertEqual(roles.read_groups({"roles": ["a"], "groups": ["b"]}), ["a"])

	def test_matches_only_the_role_profiles_of_the_site(self):
		self.assertEqual(
			roles.match_role_profiles(["group-a", "group-c", "group-z"], MAPPING), {PROFILE}
		)
		self.assertEqual(roles.match_role_profiles(["group-c"], MAPPING), set())

	def test_gives_the_matched_profile(self):
		self.sync(["group-a"])
		self.assertEqual(self.profiles_of(), [PROFILE])
		self.assertEqual(self.roles_of(), {self.role})

	def test_unites_the_profiles_of_several_groups(self):
		self.sync(["group-a", "group-b"])
		self.assertEqual(self.profiles_of(), [OTHER_PROFILE, PROFILE])
		self.assertEqual(self.roles_of(), {self.role, self.other_role})

	def test_keeps_the_profiles_given_by_hand(self):
		self.give_by_hand(HANDMADE_PROFILE)
		self.sync(["group-a"])
		self.assertEqual(self.profiles_of(), [HANDMADE_PROFILE, PROFILE])
		self.assertEqual(self.roles_of(), {self.handmade_role, self.role})

	def test_removes_a_profile_whose_group_is_gone(self):
		self.sync(["group-a"])
		self.sync([])
		self.assertEqual(self.profiles_of(), [])
		self.assertEqual(self.roles_of(), set())

	def test_leaves_the_profiles_given_by_hand_alone(self):
		self.give_by_hand(HANDMADE_PROFILE)
		self.sync(["group-a"])
		self.sync([])
		self.assertEqual(self.profiles_of(), [HANDMADE_PROFILE])
		self.assertEqual(self.roles_of(), {self.handmade_role})

	def test_does_nothing_without_a_matching_group(self):
		# Le site peut donner un rôle par défaut à tout compte neuf.
		before = self.roles_of()
		self.sync(["group-z"])
		self.assertEqual(self.profiles_of(), [])
		self.assertEqual(self.roles_of(), before)

	def test_ignores_other_providers(self):
		self.sync(["group-a"], provider="google")
		self.assertEqual(self.profiles_of(), [])

	def test_ignores_the_protected_accounts(self):
		self.sync(["group-a"], user="Administrator")
		self.assertEqual(self.profiles_of("Administrator"), [])

	def test_does_nothing_without_a_mapping(self):
		frappe.conf.pop(roles.PROFILES_SETTING)
		self.sync(["group-a"])
		self.assertEqual(self.profiles_of(), [])
