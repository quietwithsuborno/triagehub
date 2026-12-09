"""Django admin panel setup for users (with the role field) and its login page."""

from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import ValidationError
from rest_framework.throttling import AnonRateThrottle
from tickets.assignment import release_tickets
from .models import User


class AdminLoginThrottle(AnonRateThrottle):
    """Tries on the admin login page, per IP address (8G, A2).

    The same DRF limit as the API's login, so the address is found the same
    way (NUM_PROXIES, 8F). Its own scope, so it has its own rate in settings
    ("admin_login") and its own count.
    """

    scope = "admin_login"


class LimitedAdminLoginForm(AdminAuthenticationForm):
    """Django's admin login form, but over the limit it refuses every try.

    The limit is checked before the password: once it is reached, even the
    right password is refused, or a guesser would get in as soon as a guess
    was right.
    """

    def clean(self):
        if not AdminLoginThrottle().allow_request(self.request, None):
            raise ValidationError(
                "Too many login attempts from this address. Try again later.",
                code="throttled",
            )
        return super().clean()


# Use the form above on /admin/login/ (Django's own form has no limit).
admin.site.login_form = LimitedAdminLoginForm


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    """Django's normal user admin, plus a "Role" section.

    This is the only place where an account's role can be changed.
    """

    # Add the role field to both the edit form and the "add user" form.
    fieldsets = UserAdmin.fieldsets + (("Role", {"fields": ("role",)}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("Role", {"fields": ("role",)}),)

    list_display = ("username", "email", "role", "is_staff", "is_active")
    list_filter = UserAdmin.list_filter + ("role",)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # 6H-4: turning an account off frees its open tickets for the team.
        turned_off = "is_active" in form.changed_data and not obj.is_active
        # 8E (A13): so does taking the support role away (agent or admin made a
        # customer): a customer cannot see those tickets, and the team would
        # leave them alone while they still show his name.
        demoted = "role" in form.changed_data and not obj.is_support_staff
        # One check for both, so the tickets are released once, not twice.
        if change and (turned_off or demoted):
            count = release_tickets(obj, changed_by=request.user)
            if count:
                self.message_user(
                    request,
                    f"{count} open ticket(s) of {obj.username} are now unassigned.",
                )
