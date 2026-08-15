from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Application configuration for the accounts app.

    The app lives at ``apps/accounts`` on disk, so ``name`` is the dotted import
    path ``apps.accounts``. The ``accounts`` label is what
    ``AUTH_USER_MODEL = "accounts.User"`` refers to, and it keeps the table name
    short (``accounts_user`` instead of ``apps_accounts_user``).
    """

    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.accounts"
    label: str = "accounts"
