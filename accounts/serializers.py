"""Serializers for creating new accounts and for showing who is logged in."""

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from .models import User


class RegisterSerializer(serializers.ModelSerializer):
    """Sign-up data: username, email and password.

    "role" is not in fields, so a client cannot register as an agent or admin.
    Every new account gets the default role (user).
    """

    # write_only: the password is accepted but never sent back in a response.
    # It is checked in validate() below, not here, because one check needs
    # the username and email too.
    password = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = ["id", "username", "email", "password"]

    def validate(self, attrs):
        """Run all AUTH_PASSWORD_VALIDATORS from settings on the password.

        DRF calls this after each field is checked on its own. A user built
        from the sign-up data (never saved) lets the "too similar to the
        username or email" check work too (8H, A18); without a user Django
        skipped it. Errors come back under "password", as before.
        """
        user = User(username=attrs.get("username"), email=attrs.get("email", ""))
        try:
            validate_password(attrs["password"], user=user)
        except DjangoValidationError as error:
            raise serializers.ValidationError({"password": list(error.messages)})
        return attrs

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
