"""QuerySet building blocks every app in the project can inherit from.

A queryset method is shared code that stays chainable: because each method
returns a queryset, an app's own filters compose with these without either side
knowing about the other — ``Post.objects.published().newest_first()``.

The class is generic on the model it queries, so a subclass declares the model
once (``PostQuerySet(TimeStampedQuerySet["Post"])``) and every inherited method
keeps returning correctly typed rows.
"""

from datetime import datetime
from typing import TypeVar

from django.db import models

from apps.core.models import TimeStampedModel

ModelT = TypeVar("ModelT", bound=TimeStampedModel)


class TimeStampedQuerySet(models.QuerySet[ModelT]):
    """Chainable filters available to any :class:`TimeStampedModel`."""

    def created_since(self, moment: datetime) -> "TimeStampedQuerySet[ModelT]":
        """Return the rows created at or after ``moment``.

        Args:
            moment: The lower bound, compared against ``created_at``.

        Returns:
            A queryset narrowed to the rows created since ``moment``.
        """
        return self.filter(created_at__gte=moment)

    def newest_first(self) -> "TimeStampedQuerySet[ModelT]":
        """Return the rows ordered from newest to oldest.

        Returns:
            A queryset ordered by descending ``created_at``, replacing whatever
            ordering the model's ``Meta`` declares.
        """
        return self.order_by("-created_at")
