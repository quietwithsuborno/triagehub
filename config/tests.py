"""Tests for project-wide settings: what a production server needs (8L)."""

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
