"""Sur un site : la clé de connexion et host_name, d'après l'environnement.

    bench --site <site de test> run-tests --app fidfh_sso

L'écriture de site_config.json est interceptée : ces tests ne touchent pas au
fichier du site. Ils travaillent sur la clé « keycloak » du site de test : la
clé présente avant est restituée à la fin.
"""

import os
import secrets
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from fidfh_sso import setup_oidc
from fidfh_sso.setup_oidc import PROVIDER, SetupError

ISSUER = "https://id.example.org/realms/fidfh-public"
SITE_URL = "https://lms.example.org"
SETTINGS = {
	"SSO_ISSUER_URL": ISSUER,
	"SSO_CLIENT_ID": "frappe-dmz",
	"SSO_CLIENT_SECRET": secrets.token_urlsafe(16),
	"SSO_SITE_URL": SITE_URL,
}


class TestSetupOnSite(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.snapshot = None
		if frappe.db.exists("Social Login Key", PROVIDER):
			key = frappe.get_doc("Social Login Key", PROVIDER)
			cls.snapshot = key.as_dict()
			# Le champ d'un document chargé est une suite d'étoiles : le secret
			# restitué se lit par get_password.
			cls.snapshot["client_secret"] = key.get_password("client_secret")
		cls.addClassCleanup(cls.restore_key)

	@classmethod
	def restore_key(cls):
		if frappe.db.exists("Social Login Key", PROVIDER):
			frappe.delete_doc("Social Login Key", PROVIDER, force=1)
		if cls.snapshot:
			frappe.get_doc(cls.snapshot).insert()

	def setUp(self):
		# Chaque test repart sans clé.
		frappe.delete_doc("Social Login Key", PROVIDER, force=1, ignore_missing=True)
		self.enterContext(patch.dict(os.environ, SETTINGS))
		self.write_config = self.enterContext(patch("frappe.installer.update_site_config"))
		saved = frappe.conf.pop("host_name", None)
		self.addCleanup(self.restore_host_name, saved)

	def restore_host_name(self, saved):
		frappe.conf.pop("host_name", None)
		if saved is not None:
			frappe.conf.host_name = saved

	def env(self, **changes):
		for key, value in changes.items():
			if value is None:
				os.environ.pop(key, None)
			else:
				os.environ[key] = value

	def key(self):
		return frappe.get_doc("Social Login Key", PROVIDER)

	def test_creates_the_key(self):
		os.environ["SSO_CLIENT_SECRET"] = secret = secrets.token_urlsafe(16)

		result = setup_oidc.setup()

		self.assertEqual((result["key"], result["host_name_status"]), ("created", "set"))
		self.assertNotIn(secret, str(result))
		self.write_config.assert_called_once_with("host_name", SITE_URL)

		key = self.key()
		self.assertEqual(key.base_url, ISSUER)
		self.assertEqual(key.client_id, "frappe-dmz")
		self.assertEqual(key.get_password("client_secret"), secret)
		self.assertEqual(key.enable_social_login, 1)
		self.assertEqual(key.sign_ups, "Allow")
		self.assertEqual(key.user_id_property, "preferred_username")
		self.assertEqual(key.redirect_url, "/api/method/frappe.integrations.oauth2_logins.login_via_keycloak")
		self.assertEqual(key.auth_url_data, '{"response_type": "code", "scope": "openid profile email"}')

	def test_writes_nothing_when_nothing_changed(self):
		setup_oidc.setup()
		frappe.conf.host_name = SITE_URL
		self.write_config.reset_mock()
		modified = self.key().modified

		result = setup_oidc.setup()

		self.assertEqual((result["key"], result["host_name_status"]), ("unchanged", "unchanged"))
		self.assertEqual(self.key().modified, modified)
		self.write_config.assert_not_called()

	def test_follows_a_change_of_issuer(self):
		setup_oidc.setup()
		self.env(SSO_ISSUER_URL="https://id2.example.org/realms/fidfh-public")

		result = setup_oidc.setup()

		self.assertEqual(result["key"], "updated")
		self.assertEqual(self.key().base_url, "https://id2.example.org/realms/fidfh-public")

	def test_takes_the_site_name_when_no_site_url_is_given(self):
		self.env(SSO_SITE_URL=None)

		result = setup_oidc.setup()

		self.assertEqual(result["host_name"], f"https://{frappe.local.site}")
		self.write_config.assert_called_once_with("host_name", f"https://{frappe.local.site}")

	def test_keeps_the_address_of_the_site_when_none_is_given(self):
		self.env(SSO_SITE_URL=None)
		frappe.conf.host_name = "http://client1.localhost:8080"

		result = setup_oidc.setup()

		self.assertEqual(result["host_name"], "http://client1.localhost:8080")
		self.assertEqual(result["host_name_status"], "unchanged")
		self.write_config.assert_not_called()

	def test_corrects_the_address_of_the_site_when_one_is_given(self):
		frappe.conf.host_name = "http://client1.localhost:8080"

		result = setup_oidc.setup()

		self.assertEqual((result["host_name"], result["host_name_status"]), (SITE_URL, "set"))
		self.assertEqual(frappe.conf.host_name, SITE_URL)

	def test_refuses_a_site_url_with_a_port(self):
		self.env(SSO_SITE_URL="https://lms.example.org:8000")
		with self.assertRaisesRegex(SetupError, "SSO_SITE_URL"):
			setup_oidc.setup()
		self.assertFalse(frappe.db.exists("Social Login Key", PROVIDER))
		self.write_config.assert_not_called()

	def test_refuses_a_missing_secret(self):
		self.env(SSO_CLIENT_SECRET="")
		with self.assertRaisesRegex(SetupError, "SSO_CLIENT_SECRET"):
			setup_oidc.setup()
		self.assertFalse(frappe.db.exists("Social Login Key", PROVIDER))

	def test_does_nothing_without_an_issuer(self):
		self.env(SSO_ISSUER_URL="")

		self.assertIsNone(setup_oidc.setup())
		self.assertFalse(frappe.db.exists("Social Login Key", PROVIDER))
		self.write_config.assert_not_called()
