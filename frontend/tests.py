from django.test import TestCase
from django.urls import reverse

# Every UI page: its URL name, whether it opens without a login (decision
# 7D-2), and its own script (decision 7D-8). A new page gets a line here.
PAGES = [
    ("frontend:home", "no", "frontend/home.js"),
    ("frontend:login", "yes", "frontend/login.js"),
    ("frontend:register", "yes", "frontend/register.js"),
    ("frontend:dashboard", "no", "frontend/dashboard.js"),
    ("frontend:tickets", "no", "frontend/tickets.js"),
    ("frontend:ticket_new", "no", "frontend/ticket_new.js"),
    ("frontend:ticket", "no", "frontend/ticket.js"),
    ("frontend:assistant", "no", "frontend/assistant.js"),
]

# Pages whose address needs a value. The page itself holds no data, so any
# number works; whether that ticket exists is the API's answer (7H-1).
PAGE_ARGS = {"frontend:ticket": {"ticket_id": 7}}


class PageTests(TestCase):
    """The UI pages open, share base.html, and carry what the JavaScript needs.

    Django cannot run JavaScript, so the guard, the menu and the forms are
    checked by hand in the browser (decision 7-5). These tests catch a lost
    line in the HTML that the JavaScript depends on.
    """

    def get(self, name):
        return self.client.get(reverse(name, kwargs=PAGE_ARGS.get(name)))

    def test_pages_open_without_login(self):
        # Pages hold no data, so the server sends them to anyone. The API
        # guards the data, and layout.js sends visitors without a login away.
        for name, _, _ in PAGES:
            with self.subTest(page=name):
                self.assertEqual(self.get(name).status_code, 200)

    def test_pages_use_base_template(self):
        for name, _, _ in PAGES:
            with self.subTest(page=name):
                self.assertTemplateUsed(self.get(name), "frontend/base.html")

    def test_pages_load_shared_files_in_order(self):
        # layout.js uses api.js, and each page's script waits for layout.js.
        for name, _, script in PAGES:
            with self.subTest(page=name):
                html = self.get(name).content.decode()
                self.assertIn("/static/frontend/app.css", html)
                api_at = html.index("/static/frontend/api.js")
                layout_at = html.index("/static/frontend/layout.js")
                own_at = html.index("/static/" + script)
                self.assertLess(api_at, layout_at)
                self.assertLess(layout_at, own_at)

    def test_only_login_and_register_are_public(self):
        for name, public, _ in PAGES:
            with self.subTest(page=name):
                self.assertContains(self.get(name), f'data-public="{public}"')

    def test_pages_are_never_cached(self):
        # Decision 7D-9: Back must not show a stored copy of the HTML.
        for name, _, _ in PAGES:
            with self.subTest(page=name):
                self.assertIn("no-store", self.get(name)["Cache-Control"])

    def test_forms_post_so_passwords_stay_out_of_the_address(self):
        for name in ("frontend:login", "frontend:register"):
            with self.subTest(page=name):
                self.assertContains(self.get(name), 'method="post"')

    def test_ticket_page_passes_the_id_from_the_address(self):
        # ticket.js reads the id from here; only a number gets through urls.py.
        self.assertContains(self.get("frontend:ticket"), 'data-ticket-id="7"')

    def test_brand_link_goes_home(self):
        home = reverse("frontend:home")
        self.assertContains(self.get("frontend:login"), f'class="brand" href="{home}"')
