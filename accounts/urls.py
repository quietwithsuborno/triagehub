"""Auth URLs, mounted under /api/v1/auth/ in config/urls.py."""

from django.urls import path

from rest_framework_simplejwt.views import (
    TokenObtainPairView,
    TokenRefreshView,
)

from .views import MeView, RegisterView, StaffListView

urlpatterns = [
    path("register/", RegisterView.as_view(), name="register"),
    # Username and password in, access token (short-lived) and refresh token out.
    path("login/", TokenObtainPairView.as_view(), name="login"),
    # Refresh token in, new access token out, without logging in again.
    path("refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    # The logged-in account (id, username, role), for the web pages.
    path("me/", MeView.as_view(), name="me"),
    # Active agents and admins, for the assignee dropdown. Staff only.
    path("staff/", StaffListView.as_view(), name="staff"),
]
