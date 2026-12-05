"""API views for accounts: sign-up, "who am I" and the staff list. Login and refresh come from SimpleJWT."""

from rest_framework import generics
from rest_framework.permissions import AllowAny

from tickets.permissions import IsSupportStaff

from .models import User
from .serializers import MeSerializer, RegisterSerializer, StaffSerializer


class RegisterView(generics.CreateAPIView):
    """POST /api/v1/auth/register/ creates a new customer account."""

    serializer_class = RegisterSerializer
    # Open to everyone: you cannot be logged in before you have an account.
    permission_classes = [AllowAny]
    # No authentication at all on this endpoint. Otherwise an expired or
    # broken token in the request would cause a 401 even though signing up
    # needs no token.
    authentication_classes = []


class MeView(generics.RetrieveAPIView):
    """GET /api/v1/auth/me/ returns the logged-in account.

    The UI asks this after login and on every page. The role comes from the
    database each time, not from the token, so a role changed in the admin
    panel shows at once (decision 7-4). RetrieveAPIView allows only GET, so
    nobody can change their own role here: other methods get 405.
    """

    serializer_class = MeSerializer
    # No permission_classes: the default from settings (IsAuthenticated) applies.

    def get_object(self):
        # The account is always the token's owner; there is no id in the URL.
        return self.request.user


class StaffListView(generics.ListAPIView):
    """GET /api/v1/auth/staff/ lists who a ticket can be assigned to.

    Support staff only. Active agents and admins: the same people that
    TicketSerializer.validate_assigned_to accepts, so every name in the
    assignee dropdown can really be assigned.
    """

    serializer_class = StaffSerializer
    permission_classes = [IsSupportStaff]
    # The dropdown needs everyone at once, and the team is small.
    pagination_class = None

    def get_queryset(self):
        return User.objects.filter(
            role__in=User.SUPPORT_STAFF_ROLES, is_active=True
        ).order_by("username")
