"""Top-level URLs: admin panel, the versioned API, and the API docs."""

from django.conf import settings
from django.contrib import admin
from django.urls import path, include
from django.views.decorators.csp import csp_override
from django.views.generic import RedirectView
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from .views import health


def admin_path(value):
    """ADMIN_URL from settings, in the form path() needs: "secret/".

    People may write "/secret", "secret" or "secret/" in .env; all three work.
    Empty means the usual "admin/".
    """
    return (value.strip("/") or "admin") + "/"


urlpatterns = [
    # 8L: the bare address opens the app instead of a 404.
    path("", RedirectView.as_view(url="/app/", permanent=False)),
    # 8L: for the host's checker and uptime monitors (config/views.py).
    path("health/", health, name="health"),
    # 8G-2: the admin panel's address comes from .env (ADMIN_URL). Everyone
    # knows "admin/", so scanners try it first. Not a lock (the login limit and
    # a strong password are), only a less obvious door.
    path(admin_path(settings.ADMIN_URL), admin.site.urls),
    # The web pages (HTML, CSS, JavaScript) that use the API below.
    path("app/", include("frontend.urls")),
    # "v1" in the path lets a future v2 change the API without breaking
    # clients that still use v1.
    path("api/v1/auth/", include("accounts.urls")),
    path("api/v1/", include("tickets.urls")),
    path("api/v1/", include("knowledge.urls")),
]

# OpenAPI schema (machine-readable) and the Swagger page built from it. Only
# when API_DOCS is on (8L, A7): by default on this computer, off on a server.
if settings.API_DOCS:
    urlpatterns += [
        path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
        path(
            "api/docs/",
            # The Swagger page loads its scripts from a CDN, which our CSP
            # forbids. It is shown only where API_DOCS is on (not a server).
            csp_override({})(SpectacularSwaggerView.as_view(url_name="schema")),
            name="swagger-ui",
        ),
    ]
