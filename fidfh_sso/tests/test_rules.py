"""Décisions et validation d'adresses, sans Frappe ni site.

    python -m unittest fidfh_sso.tests.test_rules
"""

import json
import os
import secrets
import unittest

from fidfh_sso import sso_redirect, setup_oidc
from fidfh_sso.setup_oidc import SetupError

PATHS = ("/login", "/")
ISSUER = "https://id.fidfh.org/realms/fidfh-public"
CLIENT = {
	"issuer": ISSUER,
	"client_id": "frappe-dmz",
	"client_secret": secrets.token_urlsafe(16),
}


class TestShouldRedirect(unittest.TestCase):
	def redirect(self, **changes):
		args = {
			"path": "/login",
			"method": "GET",
			"is_guest": True,
			"bypass": False,
			"guarded": False,
			"paths": PATHS,
		}
		args.update(changes)
		return sso_redirect.should_redirect(**args)

	def test_redirects_a_visitor_who_reads_a_listed_page(self):
		self.assertTrue(self.redirect())
		self.assertTrue(self.redirect(path="/"))
		self.assertTrue(self.redirect(path="/login/"))
		self.assertTrue(self.redirect(method="HEAD"))

	def test_leaves_the_other_pages_alone(self):
		for path in ("/lms", "/lms/courses", "/desk", "/raven", "/login-with-email-link"):
			with self.subTest(path=path):
				self.assertFalse(self.redirect(path=path))

	def test_never_redirects_api_assets_and_well_known(self):
		for path in ("/api/method/ping", "/api", "/assets/js/app.js", "/.well-known/openid-configuration"):
			with self.subTest(path=path):
				self.assertFalse(self.redirect(path=path, paths=(*PATHS, path)))

	def test_leaves_writes_alone(self):
		for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
			with self.subTest(method=method):
				self.assertFalse(self.redirect(method=method))

	def test_leaves_signed_in_visitors_alone(self):
		self.assertFalse(self.redirect(is_guest=False))

	def test_leaves_the_page_when_asked(self):
		self.assertFalse(self.redirect(bypass=True))

	def test_leaves_the_page_under_a_guard(self):
		self.assertFalse(self.redirect(guarded=True))

	def test_normalize_path(self):
		self.assertEqual(sso_redirect.normalize_path("/login/"), "/login")
		self.assertEqual(sso_redirect.normalize_path("/"), "/")
		self.assertEqual(sso_redirect.normalize_path(""), "/")
		self.assertEqual(sso_redirect.normalize_path(None), "/")

	def test_wants_bypass(self):
		for value in (None, "", "0", "false"):
			with self.subTest(value=value):
				self.assertFalse(sso_redirect.wants_bypass(value))
		for value in ("1", "true", "yes"):
			with self.subTest(value=value):
				self.assertTrue(sso_redirect.wants_bypass(value))


class TestAuthorizeUrl(unittest.TestCase):
	def test_adds_response_type_when_missing(self):
		url = "https://id.fidfh.org/realms/r/protocol/openid-connect/auth?client_id=x&state=s"
		self.assertEqual(
			sso_redirect.ensure_response_type(url),
			"https://id.fidfh.org/realms/r/protocol/openid-connect/auth?response_type=code&client_id=x&state=s",
		)

	def test_leaves_a_complete_url_alone(self):
		url = "https://id.fidfh.org/realms/r/auth?response_type=code&client_id=x#top"
		self.assertEqual(sso_redirect.ensure_response_type(url), url)


class TestAddresses(unittest.TestCase):
	def test_issuer(self):
		self.assertEqual(setup_oidc.normalize_issuer(ISSUER + "/"), ISSUER)
		self.assertEqual(
			setup_oidc.normalize_issuer("http://keycloak.localhost:8180/realms/r"),
			"http://keycloak.localhost:8180/realms/r",
		)
		for value in ("id.fidfh.org/realms/r", "http://id.fidfh.org/realms/r", "https://id.fidfh.org/r?x=1", "https://id.fidfh.org:r"):
			with self.subTest(value=value), self.assertRaisesRegex(SetupError, "SSO_ISSUER_URL"):
				setup_oidc.normalize_issuer(value)

	def test_site_url(self):
		self.assertEqual(setup_oidc.site_url("", "lms.fidfh.org"), "https://lms.fidfh.org")
		self.assertEqual(setup_oidc.site_url("https://lms.fidfh.org/", "other"), "https://lms.fidfh.org")
		self.assertEqual(setup_oidc.site_url("http://client1.localhost:8080", "client1.localhost"), "http://client1.localhost:8080")

	def test_site_url_refuses_what_frappe_would_copy(self):
		# Un port, du http : Frappe les recopierait dans toutes ses URL.
		for value in ("https://lms.fidfh.org:8000", "http://lms.fidfh.org", "lms.fidfh.org", "https://lms.fidfh.org:abc"):
			with self.subTest(value=value), self.assertRaisesRegex(SetupError, "SSO_SITE_URL"):
				setup_oidc.site_url(value, "lms.fidfh.org")

	def test_is_local(self):
		for host in ("localhost", "client1.localhost", "keycloak.localhost"):
			self.assertTrue(setup_oidc.is_local(host))
		for host in ("lms.fidfh.org", "id.fidfh.org", "127.0.0.1", "localhost.evil.example.org"):
			self.assertFalse(setup_oidc.is_local(host))


class TestKeyFields(unittest.TestCase):
	def fields(self, **changes):
		args = dict(CLIENT)
		args.update(changes)
		return setup_oidc.key_fields(**args)

	def test_gives_the_keycloak_key(self):
		fields = self.fields()
		self.assertEqual(fields["base_url"], ISSUER)
		self.assertEqual(fields["enable_social_login"], 1)
		self.assertEqual(fields["custom_base_url"], 1)
		self.assertEqual(
			fields["redirect_url"],
			"/api/method/frappe.integrations.oauth2_logins.login_via_keycloak",
		)
		self.assertEqual(fields["user_id_property"], "preferred_username")
		self.assertEqual(fields["sign_ups"], "Allow")
		self.assertEqual(fields["authorize_url"], "/protocol/openid-connect/auth")

	def test_always_asks_for_a_code(self):
		self.assertEqual(json.loads(self.fields()["auth_url_data"]), {"response_type": "code", "scope": "openid profile email"})
		self.assertEqual(
			json.loads(self.fields(scope="openid profile email groups")["auth_url_data"]),
			{"response_type": "code", "scope": "openid profile email groups"},
		)

	def test_refuses_an_incomplete_setting(self):
		for changes, variable in (
			({"client_id": " "}, "SSO_CLIENT_ID"),
			({"client_secret": ""}, "SSO_CLIENT_SECRET"),
			({"signups": "Maybe"}, "SSO_SIGNUPS"),
			({"issuer": "id.fidfh.org"}, "SSO_ISSUER_URL"),
		):
			with self.subTest(changes=changes), self.assertRaisesRegex(SetupError, variable):
				self.fields(**changes)


class TestReadSettings(unittest.TestCase):
	def test_nothing_without_an_issuer(self):
		self.assertIsNone(setup_oidc.read_settings({}))
		self.assertIsNone(setup_oidc.read_settings({"SSO_ISSUER_URL": " "}))

	def test_reads_the_environment(self):
		fields = setup_oidc.read_settings({"SSO_ISSUER_URL": ISSUER, "SSO_CLIENT_ID": "lms", "SSO_CLIENT_SECRET": os.urandom(12).hex(), "SSO_SIGNUPS": "Deny", "SSO_USER_ID_PROPERTY": "preferred_username"})
		self.assertEqual(fields["sign_ups"], "Deny")
		self.assertEqual(fields["user_id_property"], "preferred_username")

	def test_names_the_missing_variable(self):
		with self.assertRaisesRegex(SetupError, "SSO_CLIENT_SECRET"):
			setup_oidc.read_settings({"SSO_ISSUER_URL": ISSUER, "SSO_CLIENT_ID": "lms"})


if __name__ == "__main__":
	unittest.main()
