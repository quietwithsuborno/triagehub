"""Serializers for creating new accounts and for showing who is logged in."""

from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from .models import User


class RegisterSerializer(serializers.ModelSerializer):
    """Sign-up data: username, email and password.

    "role" is not in fields, so a client cannot register as an agent or admin.
    Every new account gets the default role (user).
    """

    # write_only: the password is accepted but never sent back in a response.
    # validate_password runs the AUTH_PASSWORD_VALIDATORS from settings
    # (minimum length, too common, all numbers). The "too close to the
    # username" check needs the user object, so it does not run here yet.
    password = serializers.CharField(write_only=True, validators=[validate_password])

    class Meta:
        model = User
        fields = ["id", "username", "email", "password"]

    def create(self, validated_data):
        # create_user hashes the password. A plain create() would store it
        # as readable text and login would never work.
        return User.objects.create_user(**validated_data)


class MeSerializer(serializers.ModelSerializer):
    """The logged-in account, as much as the UI needs to pick its menu."""

    # A property on User, not a database field, so DRF must be told to read it.
    is_support_staff = serializers.BooleanField(read_only=True)

    class Meta:
        model = User
        fields = ["id", "username", "role", "is_support_staff"]
        read_only_fields = fields


class StaffSerializer(serializers.ModelSerializer):
    """One person a ticket can be assigned to, for the assignee dropdown."""

    class Meta:
        model = User
        fields = ["id", "username", "role"]
        read_only_fields = fields
