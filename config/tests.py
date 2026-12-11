"""Tests for project-wide settings: what a production server needs (8L)."""

from django.conf import settings
from django.core import checks
from django.test import SimpleTestCase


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
