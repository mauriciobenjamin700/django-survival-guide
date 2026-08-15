"""Tests guarding the project's swappable user model.

These assertions look trivial, and that is the point: if someone drops
``AUTH_USER_MODEL`` from the settings, every table created afterwards points at
``auth.User`` again and the mistake only shows up when it is expensive to undo.
The suite fails first instead.
"""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model

from apps.accounts.models import User


def test_project_points_at_the_custom_user_model() -> None:
    """AUTH_USER_MODEL and get_user_model() resolve to apps.accounts.User."""
    assert settings.AUTH_USER_MODEL == "accounts.User"
    assert get_user_model() is User


def test_user_table_name_is_explicit() -> None:
    """The user model names its table instead of inheriting a default."""
    assert User._meta.db_table == "accounts_user"


@pytest.mark.django_db
def test_create_user_keeps_the_built_in_behaviour() -> None:
    """Subclassing AbstractUser preserves the manager and password hashing."""
    user = User.objects.create_user("ana", password="secret123")
    assert user.check_password("secret123") is True
    assert user.password != "secret123"
    assert user.is_staff is False


@pytest.mark.django_db
def test_create_superuser_keeps_the_built_in_flags() -> None:
    """create_superuser still sets both staff and superuser flags."""
    admin = User.objects.create_superuser("root", password="secret123")
    assert admin.is_staff is True
    assert admin.is_superuser is True
