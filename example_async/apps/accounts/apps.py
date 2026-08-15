from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Application configuration for the accounts app.

    The app lives at ``apps/accounts`` on disk, so ``name`` is the dotted import
    path ``apps.accounts``. The ``accounts`` label is what
    ``AUTH_USER_MODEL = "accounts.User"`` refers to; without it the label would
    be derived from the last segment of ``name`` and the setting string would
    have to follow whatever Django guessed.

    The label does not decide the table name here: ``User.Meta.db_table`` sets
    it to ``users`` explicitly.
    """

    default_auto_field: str = "django.db.models.BigAutoField"
    name: str = "apps.accounts"
    label: str = "accounts"
