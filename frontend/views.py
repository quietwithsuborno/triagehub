from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.generic import TemplateView


@method_decorator(never_cache, name="dispatch")
class PageView(TemplateView):
    """Base for every UI page: the browser must not keep a copy of the HTML.

    Back and Forward would otherwise show a stored page, where the login
    guard in layout.js may not run again (decision 7D-9).
    """


class HomePageView(PageView):
    """The first page after login. Login required (guarded by layout.js)."""

    template_name = "frontend/home.html"


class LoginPageView(PageView):
    """The login form. Open to everyone; its script posts to the login API."""

    template_name = "frontend/login.html"


class RegisterPageView(PageView):
    """The sign-up form for new customers. Open to everyone."""

    template_name = "frontend/register.html"


class DashboardPageView(PageView):
    """Numbers for support staff. dashboard.js sends customers home, and the
    stats API answers them 403 (decision 7E-1)."""

    template_name = "frontend/dashboard.html"


class TicketListPageView(PageView):
    """The ticket list: every ticket for staff, the customer's own for
    customers. The API decides which (decision 7F-1)."""

    template_name = "frontend/tickets.html"


class TicketCreatePageView(PageView):
    """The form for a new ticket. After saving it shows what the AI decided
    (decision 7G-2)."""

    template_name = "frontend/ticket_new.html"


class TicketPageView(PageView):
    """One ticket: details, conversation, history, and the actions the person
    may take. The template only passes the id from the address on; whether
    the ticket exists or may be seen is the API's answer (decision 7H-1)."""

    template_name = "frontend/ticket.html"


class AssistantPageView(PageView):
    """Ask the PrismERP documentation, and read each module's overview.
    Open to every logged-in person, like the API behind it."""

    template_name = "frontend/assistant.html"
