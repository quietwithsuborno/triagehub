from django.views.generic import TemplateView


class TestPageView(TemplateView):
    """A plain page to prove the path URL -> view -> template works."""

    template_name = "frontend/test.html"
