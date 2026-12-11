"""Sur un site : le départ vers le fournisseur, ses exceptions et ses cookies.

    bench --site <site de test> run-tests --app fidfh_sso
"""

import secrets
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import set_request
from werkzeug.exceptions import HTTPException
from werkzeug.wrappers import Response

from fidfh_sso import sso_redirect
from fidfh_sso.sso_redirect import ATTEMPT_COOKIE, LOGOUT_COOKIE, callback_path

PROVIDER = "fidfh_sso_test"
ISSUER = "https://id.example.org/realms/test"
CALLBACK = f"/api/method/frappe.integrations.oauth2_logins.custom/{PROVIDER}"


class TestRedirectOnSite(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		key = frappe.get_doc(
			{
				"doctype": "Social Login Key",
				"provider_name": "FIDFH SSO Test",
				"social_login_provider": "Custom",
				"enable_social_login": 1,
				"client_id": "test-client",
				"client_secret": secrets.token_urlsafe(16),
				"custom_base_url": 1,
				"base_url": ISSUER,
				"authorize_url": "/protocol/openid-connect/auth",
				"access_token_url": "/protocol/openid-connect/token",
				"api_endpoint": "/protocol/openid-connect/userinfo",
				"redirect_url": CALLBACK,
				"auth_url_data": '{"response_type": "code", "scope": "openid"}',
			}
		).insert()
		cls.addClassCleanup(frappe.delete_doc, "Social Login Key", key.name, force=1)
		if key.name != PROVIDER:
			raise AssertionError(f"clé de test nommée {key.name}, attendu {PROVIDER}")
		cls.key = key

	def setUp(self):
		# Les réglages de l'app sont retirés : chaque test pose ceux qu'il éprouve,
		# quel que soit le site qui porte les tests (vu au rodage : quatre erreurs
		# sur un site réglé « sso_redirect_all », par des tests du mode par défaut).
		self.saved = {
			key: frappe.conf.pop(key, None)
			for key in (
				"sso_provider",
				"sso_redirect_paths",
				sso_redirect.ALL_SETTING,
				sso_redirect.OPEN_SETTING,
				sso_redirect.END_SESSION_SETTING,
			)
		}
		self.addCleanup(self.restore_settings)
		frappe.conf.sso_provider = PROVIDER
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.flags.fidfh_logout = False
		# Frappe de développement lit, à l'adresse d'autorisation, un cookie de
		# liaison de la connexion (CookieManager) : hors requête, il n'en a pas.
		if getattr(frappe.local, "cookie_manager", None) is None:
			frappe.local.cookie_manager = frappe.auth.CookieManager()
			self.addCleanup(setattr, frappe.local, "cookie_manager", None)

	def restore_settings(self):
		frappe.conf.pop(sso_redirect.END_SESSION_SETTING, None)
		frappe.conf.pop(sso_redirect.ALL_SETTING, None)
		frappe.conf.pop(sso_redirect.OPEN_SETTING, None)
		for key, value in self.saved.items():
			if value is not None:
				frappe.conf[key] = value

	def visit(self, path, method="GET", headers=None):
		set_request(method=method, path=path, headers=headers or {})
		sso_redirect.redirect_to_sso()

	def departure(self, path, **kwargs) -> Response:
		with self.assertRaises(HTTPException) as raised:
			self.visit(path, **kwargs)
		return raised.exception.response

	def cookies_of(self, response):
		return ";".join(response.headers.getlist("Set-Cookie"))

	def test_leaves_for_the_provider_from_login(self):
		response = self.departure("/login")

		self.assertEqual(response.status_code, 302)
		url = urlsplit(response.headers["Location"])
		self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", ISSUER + "/protocol/openid-connect/auth")
		query = parse_qs(url.query)
		self.assertEqual(query["response_type"], ["code"])
		self.assertEqual(query["client_id"], ["test-client"])
		self.assertEqual(query["scope"], ["openid"])
		self.assertTrue(query["redirect_uri"][0].endswith(CALLBACK))
		self.assertTrue(query["state"][0])
		self.assertIn(f"{ATTEMPT_COOKIE}=", self.cookies_of(response))

	def test_leaves_for_the_provider_from_the_home_page(self):
		response = self.departure("/")
		self.assertEqual(response.status_code, 302)
		self.assertIn(ISSUER, response.headers["Location"])

	def test_keeps_redirect_to_for_the_return(self):
		from frappe.utils.oauth import OAUTH_LOGIN_FLOW_CACHE_PREFIX

		response = self.departure("/login?redirect-to=/lms/courses")
		state = parse_qs(urlsplit(response.headers["Location"]).query)["state"][0]
		target = frappe.cache.get_value(f"{OAUTH_LOGIN_FLOW_CACHE_PREFIX}:{state}")
		# Frappe de développement y garde un objet (adresse de retour et liaison
		# de la connexion), la branche stable la seule adresse.
		if isinstance(target, dict):
			target = target.get("redirect_to")
		self.assertTrue(target.endswith("/lms/courses"), target)

	def test_shows_the_page_when_asked(self):
		self.visit("/login?no_sso=1")
		self.visit("/?no_sso=true")

	def test_leaves_writes_alone(self):
		self.visit("/login", method="POST")

	def test_leaves_signed_in_visitors_alone(self):
		frappe.set_user("Administrator")
		self.visit("/login")
		self.visit("/")

	def test_stops_when_a_previous_attempt_did_not_open_a_session(self):
		self.visit("/login", headers={"Cookie": f"{ATTEMPT_COOKIE}=1"})
		self.visit("/", headers={"Cookie": f"{LOGOUT_COOKIE}=1"})

	def test_leaves_api_assets_and_well_known_alone(self):
		frappe.conf.sso_redirect_paths = ["/login", "/api/method/ping", "/assets/x.js", "/.well-known/x"]
		for path in ("/api/method/ping", "/assets/x.js", "/.well-known/x"):
			with self.subTest(path=path):
				self.visit(path)

	def test_stays_on_every_page_when_no_path_is_listed(self):
		frappe.conf.sso_redirect_paths = []
		self.visit("/login")
		self.visit("/")

	def test_follows_the_paths_of_the_site(self):
		frappe.conf.sso_redirect_paths = ["/courses/"]
		self.visit("/login")
		self.assertIn(ISSUER, self.departure("/courses").headers["Location"])

	def test_shows_the_page_without_an_enabled_provider(self):
		self.addCleanup(frappe.db.set_value, "Social Login Key", PROVIDER, "enable_social_login", 1)
		frappe.db.set_value("Social Login Key", PROVIDER, "enable_social_login", 0)
		self.visit("/login")
		self.visit("/")

	def test_adds_response_type_to_an_incomplete_key(self):
		original = self.key.auth_url_data
		self.addCleanup(frappe.db.set_value, "Social Login Key", PROVIDER, "auth_url_data", original)
		frappe.db.set_value("Social Login Key", PROVIDER, "auth_url_data", '{"scope": "openid"}')
		response = self.departure("/login")
		self.assertEqual(parse_qs(urlsplit(response.headers["Location"]).query)["response_type"], ["code"])

	def test_marks_the_logout(self):
		frappe.local.flags.fidfh_logout = True
		set_request(method="POST", path="/api/method/logout")
		response = Response()
		sso_redirect.mark_on_response(response, frappe.request)
		self.assertIn(f"{LOGOUT_COOKIE}={sso_redirect.LOGOUT_JUST_OUT}", self.cookies_of(response))

	def test_after_a_logout_the_login_page_leaves_once_to_end_the_provider_session(self):
		frappe.conf.sso_logout_end_session = True
		response = self.departure("/login", headers={"Cookie": f"{LOGOUT_COOKIE}={sso_redirect.LOGOUT_JUST_OUT}"})

		self.assertEqual(response.status_code, 302)
		url = urlsplit(response.headers["Location"])
		self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", ISSUER + "/protocol/openid-connect/logout")
		query = parse_qs(url.query)
		self.assertEqual(query["client_id"], ["test-client"])
		self.assertTrue(query["post_logout_redirect_uri"][0].endswith("/login"))
		self.assertIn(f"{LOGOUT_COOKIE}={sso_redirect.LOGOUT_SESSION_ENDED}", self.cookies_of(response))

	def test_back_from_the_provider_the_login_page_is_shown(self):
		frappe.conf.sso_logout_end_session = True
		self.visit("/login", headers={"Cookie": f"{LOGOUT_COOKIE}={sso_redirect.LOGOUT_SESSION_ENDED}"})

	def test_after_a_logout_a_deep_page_leaves_too_when_the_whole_site_is(self):
		frappe.conf.sso_redirect_all = True
		frappe.conf.sso_logout_end_session = True
		response = self.departure("/courses", headers={"Cookie": f"{LOGOUT_COOKIE}={sso_redirect.LOGOUT_JUST_OUT}"})
		self.assertIn(ISSUER + "/protocol/openid-connect/logout", response.headers["Location"])

	def test_a_logout_leaves_signed_in_visitors_alone(self):
		frappe.conf.sso_logout_end_session = True
		frappe.set_user("Administrator")
		self.visit("/login", headers={"Cookie": f"{LOGOUT_COOKIE}={sso_redirect.LOGOUT_JUST_OUT}"})

	def test_a_logout_leaves_the_page_shown_when_the_site_keeps_the_provider_session(self):
		self.visit("/login", headers={"Cookie": f"{LOGOUT_COOKIE}={sso_redirect.LOGOUT_JUST_OUT}"})

	def test_a_logout_that_redirects_leaves_toward_the_provider(self):
		frappe.conf.sso_logout_end_session = True
		frappe.local.flags.fidfh_logout = True
		set_request(method="POST", path="/api/method/logout")
		response = Response(status=302, headers={"Location": "/login"})
		sso_redirect.mark_on_response(response, frappe.request)

		self.assertTrue(response.headers["Location"].startswith(ISSUER + "/protocol/openid-connect/logout?"))
		self.assertIn(f"{LOGOUT_COOKIE}={sso_redirect.LOGOUT_SESSION_ENDED}", self.cookies_of(response))

	def test_marks_the_return_from_the_provider(self):
		set_request(method="GET", path=callback_path(PROVIDER), query_string="code=c&state=s")
		response = Response()
		sso_redirect.mark_on_response(response, frappe.request)
		self.assertIn(f"{ATTEMPT_COOKIE}=", self.cookies_of(response))

	def test_marks_nothing_else(self):
		set_request(method="GET", path="/lms/courses")
		response = Response()
		sso_redirect.mark_on_response(response, frappe.request)
		self.assertEqual(self.cookies_of(response), "")
