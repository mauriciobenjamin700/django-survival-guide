"""Admin registration for the project's user model.

``AbstractUser`` subclasses keep the built-in form and fieldset layout working,
so the admin class reuses Django's ``UserAdmin`` instead of a plain
``ModelAdmin`` — that is what keeps the password field hashed on save and the
"Permissions" section grouped.
"""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from apps.accounts.models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    """Admin configuration for :class:`~apps.accounts.models.User`."""

    list_display = ["username", "email", "first_name", "last_name", "is_staff"]
    search_fields = ["username", "email", "first_name", "last_name"]
