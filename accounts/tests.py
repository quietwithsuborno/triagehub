"""Tests for sign-up, JWT login and refresh, the User model and the admin login."""

import importlib
from unittest import mock

import config.urls
from django.core.cache import cache
from django.test import override_settings
from django.urls import clear_url_caches
from rest_framework.test import APIClient, APITestCase
from rest_framework.throttling import SimpleRateThrottle
from tickets.models import Ticket
from .models import User


class RegisterTests(APITestCase):
    """POST /api/v1/auth/register/: who can sign up, and with what."""

    def test_register_creates_user_with_default_role(self):
        response = self.client.post(
            "/api/v1/auth/register/",
            {
                "username": "rahim",
                "email": "rahim@example.com",
                "password": "pass12345",
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertNotIn("password", response.data)

        user = User.objects.get(username="rahim")
        self.assertEqual(user.role, User.Role.USER)

    def test_register_ignores_role_field(self):
        self.client.post(
            "/api/v1/auth/register/",
            {
                "username": "sneaky",
                "email": "sneaky@example.com",
                "password": "pass12345",
                "role": "admin",
            },
        )

        user = User.objects.get(username="sneaky")
        self.assertEqual(user.role, User.Role.USER)

    # Regression test: register once failed with "CSRF Failed" when the same
    # browser was logged into the admin panel (shared session cookie).
    # enforce_csrf_checks=True makes the test client behave like that browser.
    def test_register_works_while_logged_in_with_session(self):
        User.objects.create_user(username="suborno", password="pass12345")
        client = APIClient(enforce_csrf_checks=True)
        client.login(username="suborno", password="pass12345")
        response = client.post(
            "/api/v1/auth/register/",
            {
                "username": "newuser",
                "email": "new@example.com",
                "password": "pass12345",
            },
        )
        self.assertEqual(response.status_code, 201)

    # A leftover or expired token must not block sign-up (authentication is
    # turned off on RegisterView).
    def test_register_ignores_invalid_token(self):
        self.client.credentials(HTTP_AUTHORIZATION="Bearer this-is-not-a-real-token")
        response = self.client.post(
            "/api/v1/auth/register/",
            {
                "username": "newuser2",
                "email": "new2@example.com",
                "password": "pass12345",
            },
        )
        self.assertEqual(response.status_code, 201)

    def test_register_rejects_short_password(self):
        response = self.client.post(
            "/api/v1/auth/register/",
            {"username": "shorty", "email": "shorty@example.com", "password": "123"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("password", response.data)
        self.assertFalse(User.objects.filter(username="shorty").exists())

    # "12345678" is long enough, so only the common-password validator stops it.
    def test_register_rejects_common_password(self):
        response = self.client.post(
            "/api/v1/auth/register/",
            {
                "username": "weakuser",
                "email": "weak@example.com",
                "password": "12345678",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("password", response.data)
        self.assertFalse(User.objects.filter(username="weakuser").exists())

    # 8H (A18): "rahimuddin1" passes the length, common and all-numbers checks,
    # so only the "too similar to the username" check can stop it. That check
    # needs to know the username, which it did not get before.
    def test_register_rejects_password_like_the_username(self):
        response = self.client.post(
            "/api/v1/auth/register/",
            {
                "username": "rahimuddin",
                "email": "rahim@example.com",
                "password": "rahimuddin1",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("similar", str(response.data["password"]))
        self.assertFalse(User.objects.filter(username="rahimuddin").exists())


class JWTAuthTests(APITestCase):
    """Login and refresh with real tokens (no force_authenticate here)."""

    def setUp(self):
        self.user = User.objects.create_user(username="rahim", password="pass12345")
        self.login_url = "/api/v1/auth/login/"

    def test_login_returns_access_and_refresh(self):
        response = self.client.post(
            self.login_url, {"username": "rahim", "password": "pass12345"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)

    def test_login_with_wrong_password_fails(self):
        response = self.client.post(
            self.login_url, {"username": "rahim", "password": "wrongpass"}
        )
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("access", response.data)

    def test_access_token_opens_ticket_list(self):
        login = self.client.post(
            self.login_url, {"username": "rahim", "password": "pass12345"}
        )
        token = login.data["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        response = self.client.get("/api/v1/tickets/")
        self.assertEqual(response.status_code, 200)

    def test_refresh_returns_new_access_token(self):
        login = self.client.post(
            self.login_url, {"username": "rahim", "password": "pass12345"}
        )
        response = self.client.post(
            "/api/v1/auth/refresh/", {"refresh": login.data["refresh"]}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.data)

    def test_refresh_with_invalid_token_fails(self):
        response = self.client.post(
            "/api/v1/auth/refresh/", {"refresh": "this-is-not-a-real-token"}
        )
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("access", response.data)


class UserModelTests(APITestCase):
    """The User model on its own, without the API."""

    def test_is_support_staff_by_role(self):
        # User(...) is not saved to the database; the property needs only role.
        user = User(role=User.Role.USER)
        agent = User(role=User.Role.AGENT)
        admin = User(role=User.Role.ADMIN)
        self.assertFalse(user.is_support_staff)
        self.assertTrue(agent.is_support_staff)
        self.assertTrue(admin.is_support_staff)


class MeTests(APITestCase):
    """GET /api/v1/auth/me/: the web pages ask who is logged in."""

    url = "/api/v1/auth/me/"

    def test_customer_sees_own_account(self):
        user = User.objects.create_user(username="rahim", password="pass12345")
        self.client.force_authenticate(user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # The whole answer, so an extra field (email, password) would fail here.
        self.assertEqual(
            response.data,
            {
                "id": user.id,
                "username": "rahim",
                "role": "user",
                "is_support_staff": False,
            },
        )

    def test_agent_is_support_staff(self):
        agent = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.client.force_authenticate(agent)
        response = self.client.get(self.url)
        self.assertEqual(response.data["role"], "agent")
        self.assertTrue(response.data["is_support_staff"])

    def test_admin_is_support_staff(self):
        admin = User.objects.create_user(
            username="farah", password="pass12345", role=User.Role.ADMIN
        )
        self.client.force_authenticate(admin)
        response = self.client.get(self.url)
        self.assertEqual(response.data["role"], "admin")
        self.assertTrue(response.data["is_support_staff"])

    def test_without_login_gets_401(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 401)

    # Decision 7-4: the role is read from the database, not from the token.
    # A real token (not force_authenticate) proves the old token sees the new role.
    def test_new_role_shows_with_an_old_token(self):
        user = User.objects.create_user(username="rahim", password="pass12345")
        login = self.client.post(
            "/api/v1/auth/login/", {"username": "rahim", "password": "pass12345"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        user.role = User.Role.AGENT
        user.save()
        response = self.client.get(self.url)
        self.assertEqual(response.data["role"], "agent")
        self.assertTrue(response.data["is_support_staff"])

    def test_cannot_change_own_role(self):
        user = User.objects.create_user(username="rahim", password="pass12345")
        self.client.force_authenticate(user)
        response = self.client.patch(self.url, {"role": "admin"})
        self.assertEqual(response.status_code, 405)
        user.refresh_from_db()
        self.assertEqual(user.role, User.Role.USER)


class StaffListTests(APITestCase):
    """GET /api/v1/auth/staff/: who a ticket can be assigned to."""

    url = "/api/v1/auth/staff/"

    def setUp(self):
        self.agent = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.admin = User.objects.create_user(
            username="farah", password="pass12345", role=User.Role.ADMIN
        )
        self.customer = User.objects.create_user(username="rahim", password="pass12345")
        # Turned off (6H): must not be offered in the dropdown.
        self.gone = User.objects.create_user(
            username="gone",
            password="pass12345",
            role=User.Role.AGENT,
            is_active=False,
        )

    def test_staff_sees_active_agents_and_admins(self):
        self.client.force_authenticate(self.agent)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # Sorted by username; no customer, no inactive agent.
        usernames = [person["username"] for person in response.data]
        self.assertEqual(usernames, ["farah", "karim"])

    def test_answer_has_only_id_username_and_role(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(set(response.data[0]), {"id", "username", "role"})

    def test_customer_gets_403(self):
        self.client.force_authenticate(self.customer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 403)

    def test_without_login_gets_401(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 401)

    # The list and validate_assigned_to must agree: every name offered in the
    # dropdown can really be assigned, so no one picks a name and gets 400.
    def test_everyone_listed_can_be_assigned(self):
        ticket = Ticket.objects.create(
            title="Printer", description="It does not print.", created_by=self.customer
        )
        self.client.force_authenticate(self.agent)
        for person in self.client.get(self.url).data:
            response = self.client.patch(
                f"/api/v1/tickets/{ticket.id}/",
                {"assigned_to": person["id"]},
                format="json",
            )
            self.assertEqual(response.status_code, 200, person["username"])


class AdminLoginLimitTests(APITestCase):
    """8G (A2): the admin panel's login page has a limit per IP address, like
    the API's login. Before, it allowed endless password guesses."""

    def setUp(self):
        # The limit counts tries in the cache. Start every test from zero.
        cache.clear()
        User.objects.create_superuser(username="boss", password="Admin-pass-2026")

    def admin_login(self, password):
        return self.client.post(
            "/admin/login/",
            {"username": "boss", "password": password, "next": "/admin/"},
        )

    def test_after_too_many_tries_even_the_right_password_is_refused(self):
        with mock.patch.dict(
            SimpleRateThrottle.THROTTLE_RATES, {"admin_login": "3/hour"}
        ):
            for _ in range(3):
                self.assertEqual(self.admin_login("wrong").status_code, 200)
            response = self.admin_login("Admin-pass-2026")
        self.assertContains(response, "Too many login attempts")
        # "_auth_user_id" is where Django's session keeps who is logged in.
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_the_right_password_still_works_under_the_limit(self):
        response = self.admin_login("Admin-pass-2026")
        self.assertEqual(response.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)


def reload_urls():
    """Make Django read config/urls.py again: it reads it only once, at start."""
    clear_url_caches()
    importlib.reload(config.urls)


class AdminAddressTests(APITestCase):
    """8G-2: the admin panel's address comes from settings (ADMIN_URL in .env).

    Each test reads config/urls.py again with the setting it wants, and
    tearDown reads it once more with the real settings for the other tests.
    """

    def tearDown(self):
        reload_urls()

    def test_the_admin_moves_to_the_address_from_settings(self):
        with override_settings(ADMIN_URL="hidden-door/"):
            reload_urls()
            self.assertEqual(self.client.get("/hidden-door/login/").status_code, 200)
            self.assertEqual(self.client.get("/admin/login/").status_code, 404)

    def test_missing_or_extra_slashes_are_fixed(self):
        with override_settings(ADMIN_URL="/hidden-door"):
            reload_urls()
            self.assertEqual(self.client.get("/hidden-door/login/").status_code, 200)

    def test_an_empty_setting_keeps_the_usual_address(self):
        with override_settings(ADMIN_URL=""):
            reload_urls()
            self.assertEqual(self.client.get("/admin/login/").status_code, 200)


class LogoutTests(APITestCase):
    """8M (U5): logout cancels the refresh token on the server.

    Before, logging out only forgot the tokens in the browser, so a refresh
    token copied earlier kept making new access tokens for a whole day.
    """

    def setUp(self):
        User.objects.create_user(username="rahim", password="pass12345")
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "rahim", "password": "pass12345"},
            format="json",
        )
        self.refresh = response.data["refresh"]

    def test_refresh_token_stops_working_after_logout(self):
        response = self.client.post(
            "/api/v1/auth/logout/", {"refresh": self.refresh}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            "/api/v1/auth/refresh/", {"refresh": self.refresh}, format="json"
        )
        self.assertEqual(response.status_code, 401)

    def test_refresh_token_works_without_logout(self):
        # The control: the same steps without logout still give a new token.
        response = self.client.post(
            "/api/v1/auth/refresh/", {"refresh": self.refresh}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.data)
