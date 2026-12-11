"""Décisions et validation d'adresses, sans Frappe ni site.

    python -m unittest fidfh_sso.tests.test_rules
"""

import json
import os
import secrets
import unittest

from fidfh_sso import access, sso_redirect, setup_oidc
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


class TestRedirectAll(unittest.TestCase):
	OPEN = sso_redirect.DEFAULT_OPEN_PREFIXES

	def redirect(self, **changes):
		args = {
			"path": "/courses",
			"method": "GET",
			"is_guest": True,
			"bypass": False,
			"guarded": False,
			"paths": PATHS,
			"open_prefixes": self.OPEN,
			"redirect_all": True,
		}
		args.update(changes)
		return sso_redirect.should_redirect(**args)

	def test_sends_a_visitor_away_from_every_page(self):
		for path in ("/", "/login", "/courses", "/courses/python", "/lms/programs", "/about", "/meet"):
			with self.subTest(path=path):
				self.assertTrue(self.redirect(path=path))

	def test_leaves_technical_paths_alone(self):
		for path in (
			"/api/method/ping",
			"/api/method/frappe.integrations.oauth2_logins.login_via_keycloak",
			"/assets/js/app.js",
			"/.well-known/openid-configuration",
			"/files/a.png",
			"/socket.io/",
			"/service-worker.js",
		):
			with self.subTest(path=path):
				self.assertFalse(self.redirect(path=path))

	def test_a_page_declared_open_stays_open(self):
		ouvert = self.OPEN + ("/meet",)
		self.assertFalse(self.redirect(path="/meet", open_prefixes=ouvert))
		self.assertFalse(self.redirect(path="/meet/salle", open_prefixes=ouvert))
		self.assertFalse(self.redirect(path="/meet/salle/", open_prefixes=ouvert))
		# Un préfixe, pas un début de nom.
		self.assertTrue(self.redirect(path="/meetings", open_prefixes=ouvert))

	def test_the_bypass_parameter_keeps_only_the_login_page(self):
		self.assertFalse(self.redirect(path="/login", bypass=True))
		self.assertFalse(self.redirect(path="/login/", bypass=True))
		for path in ("/", "/courses"):
			with self.subTest(path=path):
				self.assertTrue(self.redirect(path=path, bypass=True))

	def test_leaves_writes_and_signed_in_visitors_alone(self):
		self.assertFalse(self.redirect(method="POST"))
		self.assertFalse(self.redirect(is_guest=False))
		self.assertFalse(self.redirect(guarded=True))

	def test_without_the_setting_only_listed_pages_redirect(self):
		args = {"path": "/courses", "method": "GET", "is_guest": True, "bypass": False, "guarded": False, "paths": PATHS}
		self.assertFalse(sso_redirect.should_redirect(**args))
		args["path"] = "/login"
		self.assertTrue(sso_redirect.should_redirect(**args))


class TestShouldEndSession(unittest.TestCase):
	JUST_OUT = sso_redirect.LOGOUT_JUST_OUT
	ENDED = sso_redirect.LOGOUT_SESSION_ENDED

	def end_session(self, **changes):
		args = {
			"path": "/login",
			"method": "GET",
			"is_guest": True,
			"logged_out": self.JUST_OUT,
			"enabled": True,
			"paths": PATHS,
			"open_prefixes": sso_redirect.DEFAULT_OPEN_PREFIXES,
			"redirect_all": True,
		}
		args.update(changes)
		return sso_redirect.should_end_session(**args)

	def test_leaves_once_after_a_logout_when_the_site_asks_for_it(self):
		for path in ("/login", "/", "/courses"):
			with self.subTest(path=path):
				self.assertTrue(self.end_session(path=path))

	def test_the_step_is_taken_once(self):
		for valeur in (self.ENDED, "", None, "autre"):
			with self.subTest(valeur=valeur):
				self.assertFalse(self.end_session(logged_out=valeur))

	def test_nothing_without_the_setting(self):
		self.assertFalse(self.end_session(enabled=False))

	def test_only_the_pages_that_leave_for_the_provider(self):
		self.assertFalse(self.end_session(method="POST"))
		self.assertFalse(self.end_session(is_guest=False))
		self.assertFalse(self.end_session(path="/api/method/ping"))
		self.assertFalse(self.end_session(path="/meet/salle", open_prefixes=sso_redirect.DEFAULT_OPEN_PREFIXES + ("/meet",)))
		self.assertFalse(self.end_session(path="/courses", redirect_all=False, paths=PATHS))
		self.assertTrue(self.end_session(path="/login", redirect_all=False, paths=PATHS))


class TestRequiredGroups(unittest.TestCase):
	MAPPING = {"lms-student": "FIDFH Student", "formations": "FIDFH Staff"}

	def test_the_setting_wins(self):
		conf = {access.REQUIRED_SETTING: ["a", "b"], access.PROFILES_SETTING: self.MAPPING}
		self.assertEqual(access.required_groups(conf), ["a", "b"])

	def test_an_explicit_empty_list_lets_everyone_in(self):
		self.assertEqual(access.required_groups({access.REQUIRED_SETTING: []}), [])

	def test_without_the_setting_the_mapping_decides(self):
		self.assertEqual(access.required_groups({access.PROFILES_SETTING: self.MAPPING}), ["lms-student", "formations"])

	def test_a_single_group_is_a_list(self):
		self.assertEqual(access.required_groups({access.REQUIRED_SETTING: "a"}), ["a"])

	def test_nothing_required_without_settings(self):
		self.assertEqual(access.required_groups({}), [])
		self.assertEqual(access.required_groups({access.PROFILES_SETTING: "pas un objet"}), [])

	def test_refuses_only_when_something_is_required(self):
		self.assertFalse(access.is_refused([], []))
		self.assertFalse(access.is_refused([], None))
		self.assertTrue(access.is_refused([], ["a"]))
		self.assertTrue(access.is_refused(["other"], ["a", "b"]))
		self.assertFalse(access.is_refused(["b", "other"], ["a", "b"]))
		self.assertTrue(access.is_refused(None, ["a"]))


class TestEndSessionUrl(unittest.TestCase):
	def test_returns_to_the_site_after_the_provider_logout(self):
		self.assertEqual(
			sso_redirect.end_session_url(ISSUER + "/", "frappe_public", "https://lms.fidfh.org/login"),
			"https://id.fidfh.org/realms/fidfh-public/protocol/openid-connect/logout"
			"?client_id=frappe_public&post_logout_redirect_uri=https%3A%2F%2Flms.fidfh.org%2Flogin",
		)

	def test_refuses_what_cannot_be_used(self):
		for issuer, client, back in (
			("", "c", "https://lms.fidfh.org/login"),
			("id.fidfh.org/realms/r", "c", "https://lms.fidfh.org/login"),
			(ISSUER, " ", "https://lms.fidfh.org/login"),
			(ISSUER, "c", "/login"),
			(ISSUER, "c", "javascript:alert(1)"),
			(ISSUER, "c", None),
		):
			with self.subTest(issuer=issuer, client=client, back=back), self.assertRaises(ValueError):
				sso_redirect.end_session_url(issuer, client, back)


if __name__ == "__main__":
	unittest.main()
