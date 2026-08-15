"""View mixins every app in the project can combine with its own views.

A mixin is shared behaviour for class-based views: it plugs into the same
method chain the generic views use (``get_context_data`` here) and adds one
orthogonal concern, leaving the view free to keep its own logic.

Because the mixin sits *before* the generic view in the class declaration, its
``super()`` call reaches the generic implementation — which is why
``PageTitleMixin`` must come first in ``class PostListView(PageTitleMixin,
ListView)``.
"""

from typing import Any

from django.views.generic.base import ContextMixin


class PageTitleMixin(ContextMixin):
    """Publish a ``page_title`` variable to the template context.

    With the title in the context, ``base.html`` builds the ``<title>`` tag once
    and no template has to repeat the site suffix. Static titles are declared as
    a class attribute; dynamic ones override :meth:`get_page_title`.

    Attributes:
        page_title (str): The title used when :meth:`get_page_title` is not
            overridden. Empty means the base template falls back to the site
            name alone.
    """

    page_title: str = ""

    def get_page_title(self) -> str:
        """Return the title of the current page.

        Returns:
            The value of ``page_title``. Override to compute it from the object
            being displayed.
        """
        return self.page_title

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Add ``page_title`` to the context built by the view.

        The value is set with ``setdefault`` so an explicit ``page_title``
        passed by the view or by another mixin always wins.

        Args:
            **kwargs: Base context provided by the view.

        Returns:
            The context dictionary extended with ``page_title``.
        """
        context = super().get_context_data(**kwargs)
        context.setdefault("page_title", self.get_page_title())
        return context
