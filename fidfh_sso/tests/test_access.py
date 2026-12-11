import frappe
from frappe.tests.utils import FrappeTestCase

from fidfh_sso import access

GROUPS = ["lms-student", "formations"]
OTHER = "autre-groupe"


class TestRefuseWithoutGroup(FrappeTestCase):
	"""Le hook lit la configuration du site et lève l'exception avant toute
	écriture : aucun document n'est créé ici."""

	def setUp(self):
		super().setUp()
		# Les réglages de l'app sont retirés : chaque test pose ceux qu'il éprouve,
		# quel que soit le site qui porte les tests (vu au rodage : un site qui lit
		# ses groupes dans un autre claim refusait un compte que le test admet).
		self.saved = {
			key: frappe.conf.pop(key, None)
			for key in (access.REQUIRED_SETTING, access.PROFILES_SETTING, access.GROUPS_CLAIM_SETTING, "sso_provider")
		}
		self.addCleanup(self.restore)

	def restore(self):
		for key in self.saved:
			frappe.conf.pop(key, None)
		for key, value in self.saved.items():
			if value is not None:
				frappe.conf[key] = value

	def refuse(self, groups, user="fidfh-sso-test@example.org", provider="keycloak"):
		access.refuse_without_group(user, provider, {"groups": groups})

	def test_refuses_a_user_of_no_required_group(self):
		frappe.conf[access.REQUIRED_SETTING] = GROUPS
		for groups in ([], [OTHER], None):
			with self.subTest(groups=groups), self.assertRaises(frappe.AuthenticationError):
				self.refuse(groups)

	def test_accepts_a_user_of_a_required_group(self):
		frappe.conf[access.REQUIRED_SETTING] = GROUPS
		self.refuse(["formations"])
		self.refuse([OTHER, GROUPS[0]])

	def test_the_mapping_decides_without_the_setting(self):
		frappe.conf[access.PROFILES_SETTING] = {GROUPS[0]: "FIDFH Student"}
		self.refuse([GROUPS[0]])
		with self.assertRaises(frappe.AuthenticationError):
			self.refuse([GROUPS[1]])

	def test_an_explicit_empty_list_lets_everyone_in(self):
		frappe.conf[access.REQUIRED_SETTING] = []
		frappe.conf[access.PROFILES_SETTING] = {GROUPS[0]: "FIDFH Student"}
		self.refuse([])
		self.refuse([OTHER])

	def test_protected_users_and_other_providers_are_left_alone(self):
		frappe.conf[access.REQUIRED_SETTING] = GROUPS
		self.refuse([], user="Administrator")
		self.refuse([], user="Guest")
		self.refuse([], provider="autre")

	def test_reads_the_claim_named_by_the_site(self):
		frappe.conf[access.REQUIRED_SETTING] = GROUPS
		saved = frappe.conf.pop(access.GROUPS_CLAIM_SETTING, None)

		def restore_claim():
			if saved is not None:
				frappe.conf[access.GROUPS_CLAIM_SETTING] = saved

		self.addCleanup(restore_claim)
		frappe.conf[access.GROUPS_CLAIM_SETTING] = "roles"
		with self.assertRaises(frappe.AuthenticationError):
			access.refuse_without_group("u@example.org", "keycloak", {"groups": GROUPS, "roles": []})
		access.refuse_without_group("u@example.org", "keycloak", {"roles": [GROUPS[1]]})
