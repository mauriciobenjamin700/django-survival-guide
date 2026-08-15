from django.apps import AppConfig


class CoreConfig(AppConfig):
    """Application configuration for the shared code app.

    The app owns no table: everything it exports is abstract or reusable
    behaviour. It is still declared in ``INSTALLED_APPS`` because that is what
    makes ``{% load core_extras %}`` resolve — the template engine only looks
    for ``templatetags`` packages inside installed apps.
    """

    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.core"
    label: str = "core"
