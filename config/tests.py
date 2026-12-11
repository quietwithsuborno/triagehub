"""Tests for project-wide settings: what a production server needs (8L)."""

import importlib
import os
import subprocess
import sys
import warnings
from unittest import mock

from django.conf import settings
from django.core import checks
from django.db import OperationalError, connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import clear_url_caches
from whitenoise.middleware import WhiteNoiseMiddleware

import config.urls


def deploy_problems(tag):
    """IDs of the problems `manage.py check --deploy` finds for one tag.

    The same checks that the command runs, called from Python so a test can
    look at the result. include_deployment_checks=True adds the --deploy ones.
    """
    found = checks.run_checks(include_deployment_checks=True, tags=[tag])
    return [problem.id for problem in found]


class MailSettingsTests(SimpleTestCase):
    def test_no_development_only_mail_backend(self):
        # mail.E001: MAILERS named the console backend, which only prints email
        # on the screen. The app sends no email, so nothing should be set.
        self.assertNotIn("mail.E001", deploy_problems(checks.Tags.mail))


class StaticFilesSettingsTests(SimpleTestCase):
    """With DEBUG=False Django no longer serves CSS and JavaScript (8L, S2).

    WhiteNoise does it instead, from the folder collectstatic fills. The real
    proof is the gunicorn image with DEBUG=False (journal 8L-খ); these tests
    keep the settings from being lost.
    """

    def test_whitenoise_runs_right_after_security_middleware(self):
        # WhiteNoise's own rule: after SecurityMiddleware (so its headers are
        # still added), before everything else (so a CSS file never touches
        # sessions or the database).
        self.assertEqual(
            settings.MIDDLEWARE[:2],
            [
                "django.middleware.security.SecurityMiddleware",
                "whitenoise.middleware.WhiteNoiseMiddleware",
            ],
        )

    def test_collectstatic_has_a_folder(self):
        self.assertEqual(settings.STATIC_ROOT, settings.BASE_DIR / "staticfiles")

    def test_missing_static_folder_is_quiet_outside_production(self):
        # On this computer the image's staticfiles folder is hidden under the
        # mounted project folder, so WhiteNoise warned "No directory at:
        # /app/staticfiles/" in every test run and runserver start. Settings
        # now make an empty folder here (not on a server, where the image has
        # it and the warning would point at a broken image).
        with warnings.catch_warnings(record=True) as caught:
            WhiteNoiseMiddleware(lambda request: None)
        messages = [str(warning.message) for warning in caught]
        self.assertFalse(
            [message for message in messages if "No directory at" in message]
        )


class HttpsSettingsTests(SimpleTestCase):
    """HTTPS settings, switched on by HTTPS=True in a server's .env (8L).

    On this computer there is no HTTPS, and secure cookies would never be sent
    over http, so the admin login would break. So: off here, on on a server.
    """

    def test_off_on_this_computer(self):
        # .env here has no HTTPS=True, so cookies still travel over http.
        self.assertFalse(settings.SESSION_COOKIE_SECURE)
        self.assertFalse(settings.SECURE_SSL_REDIRECT)

    def test_server_settings_pass_the_deploy_check(self):
        # Settings are read once, when Django starts, so the only honest way
        # to try other .env values is a new Django process: the same command
        # a server would run, with the server's two values.
        env = {**os.environ, "HTTPS": "True", "DEBUG": "False"}
        result = subprocess.run(
            [sys.executable, "manage.py", "check", "--deploy"],
            cwd=settings.BASE_DIR,
            env=env,
            capture_output=True,
            text=True,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("System check identified no issues", output)


def reload_urls():
    """Make Django read config/urls.py again: it reads it only once, at start."""
    clear_url_caches()
    importlib.reload(config.urls)


class HomeAndHealthTests(TestCase):
    def test_bare_address_opens_the_app(self):
        response = self.client.get("/")
        self.assertRedirects(response, "/app/", fetch_redirect_response=False)

    def test_health_says_ok(self):
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_health_reports_a_broken_database(self):
        with mock.patch.object(
            connection, "cursor", side_effect=OperationalError("database is down")
        ):
            response = self.client.get("/health/")
        self.assertEqual(response.status_code, 503)

    def test_health_skips_the_https_redirect(self):
        # The host's checker may call it over plain http (see settings.py).
        self.assertEqual(
            subprocess_setting("SECURE_REDIRECT_EXEMPT", HTTPS="True"),
            "['^health/$']",
        )


class ApiDocsSwitchTests(TestCase):
    """A7: the API map only where API_DOCS is on (off on a server)."""

    def tearDown(self):
        reload_urls()  # back to the real settings for the other tests

    @override_settings(API_DOCS=False)
    def test_hidden_when_off(self):
        reload_urls()
        self.assertEqual(self.client.get("/api/docs/").status_code, 404)
        self.assertEqual(self.client.get("/api/schema/").status_code, 404)

    def test_off_by_default_on_a_server(self):
        self.assertEqual(subprocess_setting("API_DOCS", DEBUG="False"), "False")


class SharedCacheTests(SimpleTestCase):
    def test_every_worker_uses_the_same_cache(self):
        # A4: in PostgreSQL, not in each gunicorn worker's own memory.
        self.assertEqual(
            settings.CACHES["default"]["BACKEND"],
            "django.core.cache.backends.db.DatabaseCache",
        )


class LoggingTests(SimpleTestCase):
    def test_errors_are_printed_on_a_server(self):
        # A3: with DEBUG off, a crash used to be printed nowhere.
        self.assertEqual(
            subprocess_setting("LOGGING['root']['handlers']", DEBUG="False"),
            "['console']",
        )


class RenderSettingsTests(SimpleTestCase):
    """8O: what the server on Render needs from settings."""

    def test_render_hostname_is_allowed(self):
        hosts = subprocess_setting(
            "ALLOWED_HOSTS", RENDER_EXTERNAL_HOSTNAME="triagehub.onrender.com"
        )
        self.assertIn("triagehub.onrender.com", hosts)
        # The host's health checker calls from inside, as localhost.
        self.assertIn("localhost", hosts)

    def test_database_encryption_comes_from_env(self):
        self.assertEqual(
            subprocess_setting(
                "DATABASES['default']['OPTIONS']['sslmode']", DB_SSLMODE="require"
            ),
            "require",
        )

    def test_start_script_keeps_unix_line_endings(self):
        # A \r in start.sh would make "sh" fail on the server.
        script = (settings.BASE_DIR / "start.sh").read_bytes()
        self.assertNotIn(b"\r", script)


def subprocess_setting(name, **env_values):
    """One setting's value in a new Django process with other .env values.

    Settings are read once, at start, so other values need a new process.
    Returns the value as Python prints it (a string), e.g. "False".
    """
    code = (
        "import django; django.setup(); "
        f"from django.conf import settings; print(settings.{name})"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=settings.BASE_DIR,
        env={**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", **env_values},
        capture_output=True,
        text=True,
    )
    return result.stdout.strip() or result.stderr


class ContentSecurityPolicyTests(TestCase):
    """8M (U4, U6): scripts only from our own site."""

    def test_pages_forbid_scripts_from_elsewhere(self):
        response = self.client.get("/app/login/")
        policy = response.headers["Content-Security-Policy"]
        self.assertIn("script-src 'self'", policy)
        self.assertNotIn("unsafe-inline", policy.split("script-src")[1].split(";")[0])

    def test_mermaid_comes_from_our_static_folder(self):
        script = (
            settings.BASE_DIR / "frontend" / "static" / "frontend" / "assistant.js"
        ).read_text(encoding="utf-8")
        self.assertNotIn("cdn.jsdelivr.net", script)
        self.assertTrue(
            (
                settings.BASE_DIR
                / "frontend"
                / "static"
                / "frontend"
                / "vendor"
                / "mermaid.min.js"
            ).exists()
        )
