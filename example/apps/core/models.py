"""Model building blocks every app in the project can inherit from.

Neither class here maps to a table. Both set ``abstract = True``, which tells
Django to treat them as templates: the fields and methods are copied into each
concrete subclass, and no ``core_*`` table is ever created.

That is the cheapest kind of shared code in Django — it removes duplication
without adding a join, a query or a runtime indirection. What must *not* move
in here is domain logic: ``core`` is imported by every app, so it can never
import one back without creating a cycle.
"""

from typing import Any

from django.db import models
from django.utils.text import slugify


class TimeStampedModel(models.Model):
    """Abstract base stamping when a row was created and last changed.

    Inheriting from this class is the difference between writing the same two
    ``DateTimeField`` declarations in every model and declaring the intent once.

    Attributes:
        created_at (datetime): Stamped once, when the row is first saved.
        updated_at (datetime): Refreshed on every save.
    """

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SluggedModel(models.Model):
    """Abstract base deriving ``slug`` from another field on the first save.

    Subclasses point ``slug_source`` at the field holding the human-readable
    text — ``name`` for a tag, ``title`` for a post — and the slug is filled
    from it whenever it is left blank. An explicit slug is never overwritten,
    so a published URL stays stable when the title is edited.

    Attributes:
        slug_source (str): Name of the field the slug is derived from.
        slug (str): URL-safe identifier, unique across the table.
    """

    slug_source: str = "name"

    slug = models.SlugField(max_length=220, unique=True, blank=True)

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Fill ``slug`` from ``slug_source`` when it is still empty.

        Args:
            *args: Positional arguments forwarded to ``Model.save``.
            **kwargs: Keyword arguments forwarded to ``Model.save``.
        """
        if not self.slug:
            self.slug = slugify(getattr(self, self.slug_source))
        super().save(*args, **kwargs)
