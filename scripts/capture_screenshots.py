"""Capture the screenshots embedded in ``docs/`` from the running example blog.

Everything happens in a temporary directory: ``example/`` is copied there, a
fresh SQLite database is migrated and seeded, and the development server runs on
a free port. The local ``example/db.sqlite3`` is never touched. Dates are pinned
so that running the script again does not produce spurious image diffs.

The images of ``docs/frontend/html.md`` are rendered from the HTML blocks of the
page itself, one image per locale, so they cannot drift from the code shown.

Usage:
    make docs-screenshots
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager

from playwright.sync_api import Browser, Page, sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "example"
DOCS = ROOT / "docs"
IMAGES = DOCS / "img"

USERNAME = "demo"
PASSWORD = "demo12345"
POST_PATH = "/posts/why-class-based-views-scale/"
PUBLIC_URL = "http://127.0.0.1:8000"
WIDTH = 1000
STARTUP_TIMEOUT_SECONDS = 30.0

HTML_BLOCK_RE = re.compile(r"^```html\n(.*?)^```", re.S | re.M)
HTML_PAGES: dict[str, str] = {"html.md": "", "html.en.md": ".en"}

PREPARE_DATA = """
from datetime import UTC, datetime, timedelta
from django.contrib.auth import get_user_model
from apps.blog.models import Comment, Post
get_user_model().objects.update(is_staff=True, is_superuser=True)
start = datetime(2026, 1, 5, 12, tzinfo=UTC)
for day, post in enumerate(Post.objects.order_by("pk")):
    moment = start + timedelta(days=day)
    Post.objects.filter(pk=post.pk).update(published_at=moment, created_at=moment)
    Comment.objects.filter(post=post).update(created_at=moment + timedelta(hours=3))
"""


def run_manage(project: pathlib.Path, *args: str) -> None:
    """Run a management command inside a project directory.

    Args:
        project: Directory that contains ``manage.py``.
        *args: Command name followed by its arguments.
    """
    subprocess.run([sys.executable, "manage.py", *args], cwd=project, check=True)


def free_port() -> int:
    """Return a TCP port that is currently free on the loopback interface.

    Returns:
        The port number picked by the operating system.
    """
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@contextmanager
def serve(project: pathlib.Path) -> Iterator[str]:
    """Run the development server of a project for the duration of the block.

    Args:
        project: Directory that contains ``manage.py``.

    Yields:
        The base URL of the running server, without a trailing slash.

    Raises:
        RuntimeError: If the server does not answer before the timeout.
    """
    base_url = f"http://127.0.0.1:{free_port()}"
    server = subprocess.Popen(
        [
            sys.executable,
            "manage.py",
            "runserver",
            "--noreload",
            base_url.removeprefix("http://"),
        ],
        cwd=project,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        while True:
            try:
                urllib.request.urlopen(base_url, timeout=2).close()
                break
            except (urllib.error.URLError, OSError) as error:
                if server.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"Server failed to start: {project}") from error
                time.sleep(0.2)
        yield base_url
    finally:
        server.terminate()
        server.wait()


def save(page: Page, name: str, *, full_page: bool = True) -> None:
    """Write a screenshot of the current page to ``docs/img``.

    Args:
        page: Page that is already showing the desired content.
        name: File name without the extension.
        full_page: Capture the whole document instead of only the viewport.
    """
    path = IMAGES / f"{name}.png"
    page.screenshot(path=path, full_page=full_page, animations="disabled")
    print(f"wrote {path.relative_to(ROOT)}")


def capture_blog(browser: Browser, base_url: str) -> None:
    """Capture the public pages, the admin and the browsable API.

    Args:
        browser: Running browser instance.
        base_url: Base URL of the seeded example blog. Its random port is
            replaced by ``PUBLIC_URL`` in the API capture, which prints links.
    """
    page = browser.new_page(viewport={"width": WIDTH, "height": 600})

    page.goto(f"{base_url}/")
    save(page, "blog-post-list")

    page.goto(f"{base_url}{POST_PATH}")
    save(page, "blog-post-detail")

    page.goto(f"{base_url}/login/")
    page.fill("[name=username]", USERNAME)
    page.fill("[name=password]", "wrong-password")
    page.click("form button[type=submit]")
    save(page, "blog-login-error", full_page=False)

    page.fill("[name=username]", USERNAME)
    page.fill("[name=password]", PASSWORD)
    page.click("form button[type=submit]")
    page.wait_for_url(f"{base_url}/")

    page.set_viewport_size({"width": 1200, "height": 600})
    page.goto(f"{base_url}/admin/blog/post/")
    save(page, "admin-post-list", full_page=False)

    page.set_viewport_size({"width": 1700, "height": 900})
    page.click("#result_list tbody tr:last-child th a")
    page.click("#toggle-nav-sidebar")
    page.locator("#comments-group").screenshot(
        path=IMAGES / "admin-comment-inline.png", animations="disabled"
    )
    print("wrote docs/img/admin-comment-inline.png")

    page.set_viewport_size({"width": WIDTH, "height": 600})
    page.goto(f"{base_url}/api/tags/")
    page.evaluate(
        "([from, to]) => { document.body.innerHTML ="
        " document.body.innerHTML.replaceAll(from, to); }",
        [base_url, PUBLIC_URL],
    )
    save(page, "drf-browsable-api")
    page.close()


def capture_welcome(browser: Browser, workdir: pathlib.Path) -> None:
    """Capture the welcome page of a brand-new Django project.

    Args:
        browser: Running browser instance.
        workdir: Empty directory where the project is created.
    """
    subprocess.run(
        [sys.executable, "-m", "django", "startproject", "config", "."],
        cwd=workdir,
        env={k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"},
        check=True,
    )
    with serve(workdir) as base_url:
        page = browser.new_page(viewport={"width": WIDTH, "height": 640})
        page.goto(base_url)
        save(page, "django-welcome", full_page=False)
        page.close()


def capture_html_pages(browser: Browser) -> None:
    """Render the first page and the form taught in ``frontend/html.md``.

    Args:
        browser: Running browser instance.

    Raises:
        RuntimeError: If a page no longer contains the expected HTML blocks.
    """
    for file_name, suffix in HTML_PAGES.items():
        source = (DOCS / "frontend" / file_name).read_text(encoding="utf-8")
        blocks = HTML_BLOCK_RE.findall(source)
        first = next((b for b in blocks if b.startswith("<!doctype html>")), None)
        form = next((b for b in blocks if b.startswith("<form")), None)
        if first is None or form is None:
            raise RuntimeError(f"Expected HTML blocks not found in {file_name}")
        page = browser.new_page(viewport={"width": 640, "height": 180})
        page.set_content(first)
        save(page, f"html-first-page{suffix}")
        page.set_content(form)
        save(page, f"html-form{suffix}")
        page.close()


def main() -> None:
    """Capture every documentation screenshot."""
    IMAGES.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as playwright:
        workdir = pathlib.Path(tmp)
        blog = workdir / "example"
        shutil.copytree(
            EXAMPLE, blog, ignore=shutil.ignore_patterns("*.sqlite3", "__pycache__")
        )
        run_manage(blog, "migrate", "--verbosity=0")
        run_manage(blog, "seed_blog")
        run_manage(blog, "shell", "--verbosity=0", "--command", PREPARE_DATA)

        fresh = workdir / "fresh"
        fresh.mkdir()

        browser = playwright.chromium.launch()
        with serve(blog) as base_url:
            capture_blog(browser, base_url)
        capture_welcome(browser, fresh)
        capture_html_pages(browser)
        browser.close()


if __name__ == "__main__":
    main()
