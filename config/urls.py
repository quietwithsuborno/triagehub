"""Top-level URLs: admin panel, the versioned API, and the API docs."""

from django.conf import settings
from django.contrib import admin
from django.urls import path, include
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView


def admin_path(value):
    """ADMIN_URL from settings, in the form path() needs: "secret/".

    People may write "/secret", "secret" or "secret/" in .env; all three work.
    Empty means the usual "admin/".
    """
    return (value.strip("/") or "admin") + "/"


urlpatterns = [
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
    # OpenAPI schema (machine-readable) and the Swagger page built from it.
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),
]
