from django.test import TestCase
from django.urls import reverse


class TestPageTests(TestCase):
    """The frontend foundation: the page opens and loads the shared CSS and JS."""

    def test_page_opens_without_login(self):
        # Pages hold no data, so they open without a login; the API guards data.
        response = self.client.get(reverse("frontend:test"))
        self.assertEqual(response.status_code, 200)

    def test_page_uses_base_template(self):
        response = self.client.get(reverse("frontend:test"))
        self.assertTemplateUsed(response, "frontend/base.html")

    def test_page_links_shared_css_and_js(self):
        # If base.html loses these lines, every page loses its style and api().
        response = self.client.get(reverse("frontend:test"))
        self.assertContains(response, "/static/frontend/app.css")
        self.assertContains(response, "/static/frontend/api.js")
