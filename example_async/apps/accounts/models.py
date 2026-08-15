"""The project's user model.

Every Django project should own its user model *before* the first ``migrate``,
because the tables created by that first run point their foreign keys at
whatever ``AUTH_USER_MODEL`` said at the time. Swapping it afterwards means
rebuilding those tables by hand.

That is why this app exists even though the blog needs no extra login data: the
swap is done up front, so the day a field is needed it is an ordinary migration
instead of a rescue operation.
"""

from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """The application user, pointed at by ``settings.AUTH_USER_MODEL``.

    Subclassing ``AbstractUser`` keeps every built-in field and behaviour
    (``username``, ``email``, ``password``, ``is_staff``, groups, permissions)
    and leaves the class open for project-specific fields.

    No extra field is declared yet, and that is deliberate: blog-specific data
    such as ``bio`` and ``website`` belongs to
    :class:`~apps.blog.models.Author`, the public profile attached to this user,
    not to the record that holds credentials.
    """

    class Meta:
        db_table = "accounts_user"
        ordering = ["username"]
        verbose_name = "User"
        verbose_name_plural = "Users"

    def __str__(self) -> str:
        """Return the username for admin and shell display."""
        return self.username
