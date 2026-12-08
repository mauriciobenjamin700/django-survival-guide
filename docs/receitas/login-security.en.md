# Login security: brute force, 2FA, magic links and roles

The [Production stack](../libs/production-stack.md#2-login-security-axes-2fa-cors)
shows **which** login libraries go together and in what order they enter the
settings. This page goes one level deeper: how each one **really** behaves in
production, where it bites, and the code that closes the holes none of them
closes on its own.

There are eight recipes. Each one solves one problem, and all of them use the
blog from `example/` (`Post`, `Author`, `Tag`, `Comment` and the `User` from
`apps/accounts`).

!!! quote "Think like a child 🧒"
    Picture the **front desk of a building**. The safe keeps the keys
    scrambled (Argon2). The doorman recognises you by your name **or** your
    nickname (custom backend). If someone gets the password wrong too many
    times, the doorman closes the gate for a while (axes). People who work in
    the building show a badge **and** a code from their phone (2FA). A visitor
    gets a slip of paper that opens **one** room and expires in half an hour
    (magic link). Each badge has a colour that says which floors the person
    may enter (roles). And the switch on the wall turns on the new wing
    without calling the electrician (feature flag).

## Use case

The blog has grown. Now it has:

- **editors** who use the admin and publish any post;
- **moderators** who only approve comments;
- **guest authors** who need to review the draft of their own post without
  having (or remembering) a password;
- readers who type sometimes the **e-mail**, sometimes the **username** at
  login;
- a bot trying common passwords on `/admin/` every night;
- a new comment editor the team wants to turn on for staff first.

The question: what to install, in which order to configure it, and what no
library does for you?

## Recipes

### 1. Argon2 — the strongest password hash Django ships

!!! quote "📖 Official documentation"
    <https://docs.djangoproject.com/en/6.0/topics/auth/passwords/>

Django already knows how to use Argon2; it just does not ship the dependency.
The hasher listed **first** in `PASSWORD_HASHERS` writes new passwords; the
following ones only **check** the old ones.

```bash
uv add "django[argon2]"
```

```python
# config/settings.py
PASSWORD_HASHERS: list[str] = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]
```

A test pins the policy and proves an old password is **rewritten** as Argon2
on the first successful login:

```python
# apps/accounts/tests/test_password_hashers.py
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

ARGON2_FIRST: list[str] = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
PBKDF2_ONLY: list[str] = ["django.contrib.auth.hashers.PBKDF2PasswordHasher"]


@override_settings(PASSWORD_HASHERS=ARGON2_FIRST)
class PasswordHasherTests(TestCase):
    """Pin the hashing policy: Argon2 for new hashes, PBKDF2 kept for old ones."""

    def test_new_password_is_hashed_with_argon2(self) -> None:
        """A password set today is stored as an Argon2 hash."""
        user = get_user_model().objects.create_user(
            username="ana", password="correct-horse-battery"
        )
        self.assertTrue(user.password.startswith("argon2$"))

    def test_legacy_hash_is_upgraded_on_successful_login(self) -> None:
        """A PBKDF2 hash is rewritten as Argon2 when the password checks out."""
        with override_settings(PASSWORD_HASHERS=PBKDF2_ONLY):
            user = get_user_model().objects.create_user(
                username="bia", password="correct-horse-battery"
            )
        self.assertTrue(user.password.startswith("pbkdf2_sha256$"))

        self.assertTrue(user.check_password("correct-horse-battery"))

        user.refresh_from_db()
        self.assertTrue(user.password.startswith("argon2$"))
```

!!! danger "Never remove the old hasher from the list"
    The upgrade only happens **at login**. Someone who has not logged in for
    months still has a PBKDF2 hash in the database; removing
    `PBKDF2PasswordHasher` locks those people out with no error on screen,
    just "wrong password".

!!! tip "Fast tests, slow production"
    Argon2 is slow **on purpose**, and a suite that creates hundreds of users
    feels it. In the **test** settings (and only there), use
    `PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]`.
    The test above still holds because it pins the list with
    `override_settings`.

Goes well with: [Authentication](../tutorial/authentication.md) (where hashing
first shows up) and the backend from recipe 2.

### 2. Custom backend — log in with e-mail **or** username

!!! quote "📖 Official documentation"
    <https://docs.djangoproject.com/en/6.0/topics/auth/customizing/>

An authentication backend is a class with `authenticate()`. Django calls each
entry of `AUTHENTICATION_BACKENDS` in order until one returns a user. No
library needed:

```python
# apps/accounts/backends.py
import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.base_user import AbstractBaseUser
from django.db.models import Q
from django.http import HttpRequest

logger = logging.getLogger(__name__)


class EmailOrUsernameBackend(ModelBackend):
    """Authenticate with either the username or the e-mail address.

    The form field keeps the name ``username``: the admin login, the
    two-factor wizard and django-axes all read the credential from it. Only
    the lookup changes. Inheriting from ``ModelBackend`` keeps permission
    resolution (``has_perm``, groups) exactly as Django ships it.
    """

    def authenticate(
        self,
        request: HttpRequest | None,
        username: str | None = None,
        password: str | None = None,
        **kwargs: object,
    ) -> AbstractBaseUser | None:
        """Return the single active user matching the identifier and password.

        When no account or more than one account matches, the password is
        still hashed once, so the response time does not reveal which
        identifiers exist.

        Args:
            request: The current request, or ``None`` outside a request.
            username: What the person typed: a username or an e-mail.
            password: The raw password.
            **kwargs: Extra credentials, ignored by this backend.

        Returns:
            The authenticated user, or ``None`` to let the next backend try.
        """
        if not username or password is None:
            return None

        user_model = get_user_model()
        matches = list(
            user_model.objects.filter(
                Q(username__iexact=username) | Q(email__iexact=username)
            )[:2]
        )
        if len(matches) != 1:
            if matches:
                logger.warning("Login identifier matched more than one account.")
            user_model().set_password(password)
            return None

        user = matches[0]
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
```

```python
# config/settings.py
AUTHENTICATION_BACKENDS: list[str] = [
    "apps.accounts.backends.EmailOrUsernameBackend",
]
```

!!! warning "`AbstractUser.email` is not unique"
    Two accounts can share an e-mail, each with its own password: there is no
    way to guess which one the person meant. That is why the backend
    **refuses and logs** when it finds more than one. The real fix is a
    `UniqueConstraint(Lower("email"), name="unique_user_email")` on `User`,
    which is just a migration because you [swapped the user early](../tutorial/custom-user.md).

!!! tip "Constant time"
    The `set_password()` on an empty user when nothing matches is not
    decoration: without it, "e-mail does not exist" answers in 1 ms and "wrong
    password" in 100 ms, and an attacker learns which e-mails have an account
    just by timing. `ModelBackend` itself does the same.

!!! tip "What about phone numbers?"
    Same idea: normalise what the person typed to **E.164** before the lookup
    (`+5511987654321`), exactly as the field stores it. The helper is in the
    phone recipe on the [Brazil](brazil.md) page.

Goes well with: axes (recipe 3), which needs to know that `ana@example.com`
and `ana` are the **same** account.

### 3. django-axes (+ django-ipware) — brute-force lockout

!!! quote "📖 Official documentation"
    <https://django-axes.readthedocs.io/en/latest/> ·
    ipware: <https://pypi.org/project/django-ipware/>

Axes counts `authenticate()` failures and, past the limit, refuses attempts
until the cool-off expires. The `[ipware]` extra brings the library that finds
the client's real IP.

```bash
uv add "django-axes[ipware]"
```

```python
# config/settings.py
from datetime import timedelta

INSTALLED_APPS += ["axes"]

AUTHENTICATION_BACKENDS: list[str] = [
    "axes.backends.AxesStandaloneBackend",
    "apps.accounts.backends.EmailOrUsernameBackend",
]

AXES_FAILURE_LIMIT: int = 5
AXES_COOLOFF_TIME: timedelta = timedelta(minutes=15)
AXES_USE_ATTEMPT_EXPIRATION: bool = True
AXES_RESET_ON_SUCCESS: bool = True
AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT: bool = False
AXES_LOCKOUT_PARAMETERS: list[str] = ["username"]
SILENCED_SYSTEM_CHECKS: list[str] = ["axes.W006"]
AXES_USERNAME_CALLABLE: str = "apps.accounts.lockout.canonical_username"
AXES_LOCKOUT_CALLABLE: str = "apps.accounts.lockout.lockout_response"
AXES_SENSITIVE_PARAMETERS: list[str] = ["username", "auth-username", "ip_address"]
AXES_IPWARE_META_PRECEDENCE_ORDER: tuple[str, ...] = ("HTTP_X_REAL_IP", "REMOTE_ADDR")
```

`AxesMiddleware` goes **last** in `MIDDLEWARE` (the full list is in recipe 4).
The two callables point at this module:

```python
# apps/accounts/lockout.py
from http import HTTPStatus

from django.contrib.auth import get_user_model
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render

LOCKOUT_MESSAGE: str = (
    "Access temporarily blocked after too many attempts. Please try again later."
)


def canonical_username(
    request: HttpRequest, credentials: dict[str, str] | None = None
) -> str:
    """Reduce whatever the person typed to the account's real username.

    Used as ``AXES_USERNAME_CALLABLE``. Axes counts failures under the typed
    value but resets them, on success, under ``user.get_username()``. When
    people may type the e-mail, both must collapse to the same key, or the
    counter is never reset and each identifier gets its own budget.

    Args:
        request: The login request.
        credentials: The keyword arguments given to ``authenticate()``.

    Returns:
        The username of the single matching account, the typed value when
        none or several match, or ``""`` when nothing was typed (for example,
        a magic-link token).
    """
    typed = (credentials or {}).get("username") or request.POST.get("username", "")
    if not typed:
        return ""
    user_model = get_user_model()
    usernames = list(
        user_model.objects.filter(email__iexact=typed).values_list(
            user_model.USERNAME_FIELD, flat=True
        )[:2]
    )
    return usernames[0] if len(usernames) == 1 else typed


def lockout_response(
    request: HttpRequest,
    original_response: HttpResponse | None = None,
    credentials: dict[str, str] | None = None,
) -> HttpResponse:
    """Answer a locked-out attempt with one generic message.

    Used as ``AXES_LOCKOUT_CALLABLE``. The message never says which
    credential failed nor whether the account exists, so the lockout page
    cannot be used to enumerate accounts.

    Args:
        request: The blocked request.
        original_response: The response the view would have returned.
        credentials: The credentials of the blocked attempt.

    Returns:
        A 429 response: JSON for API clients, HTML for browsers.
    """
    status = HTTPStatus.TOO_MANY_REQUESTS
    if request.path.startswith("/api/") or not request.accepts("text/html"):
        return JsonResponse({"detail": LOCKOUT_MESSAGE}, status=status)
    return render(
        request, "accounts/lockout.html", {"message": LOCKOUT_MESSAGE}, status=status
    )
```

To unlock someone by hand: `python manage.py axes_reset_username ana`.

!!! warning "Two orders that matter"
    `AxesStandaloneBackend` is the **first** entry of
    `AUTHENTICATION_BACKENDS`: it refuses a locked-out user before any
    backend spends a hash. `AxesMiddleware` is the **last** entry of
    `MIDDLEWARE`: it only renders the lockout response on the way out, after
    the backend has already refused.

!!! warning "Lock by user or by IP?"
    By **IP**, a whole office behind one NAT gets locked together, and a
    distributed attack (one IP per attempt) walks right through. By **user**,
    the distributed attack is stopped, but anyone can lock someone else's
    account by failing on purpose. Choose deliberately. With only
    `"username"`, axes warns `axes.W006` (without the IP, rotating the
    User-Agent would dodge the limit); with a **single** parameter, axes sums
    the user's failures across all rows and the warning does not apply,
    hence `SILENCED_SYSTEM_CHECKS`. Test your own case before silencing it.

!!! danger "Behind a proxy, the IP lies"
    Out of the box axes uses `REMOTE_ADDR`, which behind nginx is **nginx's**
    IP: locking "one IP" locks the whole site. And turning on
    `X-Forwarded-For` is not enough: the client can send that header already
    filled in, the proxy only **appends** to it, and the attacker picks the IP
    they are counted under. Use a header **your** proxy overwrites on every
    request (`proxy_set_header X-Real-IP $remote_addr;` in nginx) or tell
    axes how many proxies there are with `AXES_IPWARE_PROXY_COUNT`. Only do
    this when the proxy really exists; without it, the header comes from the
    client.

!!! warning "What axes stores in the database"
    Each failure becomes an `AccessAttempt` holding the attempt's POST data,
    visible in the admin. Axes masks the password and the names in
    `AXES_SENSITIVE_PARAMETERS`. Multi-step forms (like the two-factor login)
    prefix their fields (`auth-username`, `auth-password`): check in the admin
    that nothing shows up in clear text and list the prefixed names.

!!! tip "Three settings that prevent surprises"
    - `AXES_USERNAME_CALLABLE`: with the backend from recipe 2, without it
      `ana@...` and `ana` get **two** counters, and a success resets the
      wrong one.
    - `AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT = False`: otherwise each
      attempt during the lockout **restarts** the clock, and "try again in 15
      minutes" becomes a lie.
    - `AXES_USE_ATTEMPT_EXPIRATION = True`: each failure expires on its own,
      giving the rule "5 errors in 15 minutes" instead of "15 minutes without
      an error".

!!! warning "Progressive lockout (`AXES_LOCKOUT_TIERS`)"
    Axes 9 accepts lockout tiers (5 errors → 5 min, 10 → 1 h...) with
    `LockoutTier`, and the docs suggest `from axes.conf import LockoutTier`
    **inside the settings**. On axes 9.1.0 that breaks startup
    (`AttributeError: ... AXES_ACCESS_FAILURE_LOG_PER_USER_LIMIT`), because
    `axes.conf` reads the settings while they are still being loaded. Until
    your version fixes it, stick to a fixed time or use a callable in
    `AXES_COOLOFF_TIME` that computes the time from the history.

Goes well with: custom backend (recipe 2), 2FA (recipe 4), magic link
(recipe 5) and allauth (recipe 6, which needs a bridge).

### 4. django-otp + django-two-factor-auth — mandatory second factor

!!! quote "📖 Official documentation"
    django-otp: <https://django-otp-official.readthedocs.io/en/stable/> ·
    two-factor-auth: <https://django-two-factor-auth.readthedocs.io/en/stable/>

`django-otp` is the engine (TOTP devices, backup codes,
`request.user.is_verified()`); `django-two-factor-auth` ships the screens:
multi-step login, enrolment with a QR code, backup codes.

```bash
uv add django-otp django-two-factor-auth
```

```python
# config/settings.py
INSTALLED_APPS += [
    "django_otp",
    "django_otp.plugins.otp_static",
    "django_otp.plugins.otp_totp",
    "two_factor",
]

MIDDLEWARE: list[str] = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.accounts.middleware.RequireTwoFactorMiddleware",
    "axes.middleware.AxesMiddleware",
]

LOGIN_URL: str = "two_factor:login"
TWO_FACTOR_REQUIRED: bool = True
TWO_FACTOR_REMEMBER_COOKIE_AGE: int = 60 * 60 * 24 * 30
TWO_FACTOR_REMEMBER_COOKIE_SECURE: bool = True
TWO_FACTOR_REMEMBER_COOKIE_SAMESITE: str = "Strict"
```

```python
# config/urls.py
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import URLPattern, URLResolver, include, path
from two_factor.admin import AdminSiteOTPRequired
from two_factor.urls import urlpatterns as two_factor_urls

admin.site.__class__ = AdminSiteOTPRequired

urlpatterns: list[URLPattern | URLResolver] = [
    path("admin/", admin.site.urls),
    path("", include(two_factor_urls)),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("api/", include("apps.blog.api.urls", namespace="blog-api")),
    path("", include("apps.blog.urls", namespace="blog")),
]
```

Login now lives at `/account/login/` and authenticator enrolment at
`/account/two_factor/setup/`. What is missing is the piece **neither library
ships**: making enrolment mandatory.

```python
# apps/accounts/middleware.py
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import Resolver404, resolve, reverse
from django_otp import user_has_device

EXEMPT_URL_NAMES: frozenset[str] = frozenset(
    {
        "two_factor:login",
        "two_factor:setup",
        "two_factor:qr",
        "two_factor:setup_complete",
        "two_factor:backup_tokens",
        "logout",
    }
)
EXEMPT_PATH_PREFIXES: tuple[str, ...] = ("/static/", "/media/")


class RequireTwoFactorMiddleware:
    """Force staff members to enroll and use a second factor.

    Neither django-otp nor django-two-factor-auth makes enrollment
    mandatory: a staff member without a device logs in with the password
    alone. Enforcing it here, instead of decorating views one by one, means
    a view someone forgot to protect is still covered.

    It must come after ``OTPMiddleware``, which adds ``is_verified()`` to
    ``request.user``.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Store the next layer of the middleware chain.

        Args:
            get_response: The callable that produces the response.
        """
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Divert unverified staff members and let everybody else through.

        Args:
            request: The incoming request.

        Returns:
            A redirect or a 403 for unverified staff, the view's response
            otherwise.
        """
        return self.divert(request) or self.get_response(request)

    def divert(self, request: HttpRequest) -> HttpResponse | None:
        """Decide whether the request must be sent to the 2FA screens.

        A staff member who already has a device but is not verified got in
        through a path that skips the wizard (a magic link, for example), so
        they are sent back to the full login.

        Args:
            request: The incoming request.

        Returns:
            The diverting response, or ``None`` to continue normally.
        """
        if not settings.TWO_FACTOR_REQUIRED:
            return None
        user = request.user
        if not user.is_authenticated or not user.is_staff:
            return None
        if user.is_verified() or self.is_exempt(request):
            return None

        target = "two_factor:login" if user_has_device(user) else "two_factor:setup"
        if request.path.startswith("/api/") or not request.accepts("text/html"):
            return JsonResponse(
                {"detail": "two_factor_required", "url": reverse(target)},
                status=403,
            )
        return redirect(target)

    def is_exempt(self, request: HttpRequest) -> bool:
        """Tell whether the path belongs to the 2FA flow itself.

        Without these exemptions the redirect would land on a page that
        redirects again, in a loop.

        Args:
            request: The incoming request.

        Returns:
            ``True`` for static files and the login, setup and logout pages.
        """
        if request.path.startswith(EXEMPT_PATH_PREFIXES):
            return True
        try:
            match = resolve(request.path_info)
        except Resolver404:
            return False
        return match.view_name in EXEMPT_URL_NAMES
```

!!! danger "Installing 2FA does not make anyone use it"
    With both libraries installed, an editor **without a device** logs in with
    the password alone, and `AdminSiteOTPRequired` simply hides the admin from
    them without saying what to do. The middleware above is what turns "2FA
    available" into "2FA mandatory for staff": no device, off to enrolment;
    a device but not verified, back to the full login.

!!! warning "Middleware, not mixin"
    `OTPRequiredMixin` and `@otp_required` exist, but they protect **one**
    view at a time. The view someone forgets to decorate becomes a silent
    hole. A middleware covers all of them, including the ones not written
    yet.

!!! warning "The exemption list prevents the loop"
    Login, enrolment, the QR code and logout **must** pass, or the middleware
    sends you to setup, which sends you to setup... API requests get a `403`
    with JSON instead of a redirect: a `fetch` that receives a `302` to an
    HTML page breaks in a way that is hard to debug.

!!! tip "Turn it on with a setting, not a switch"
    `TWO_FACTOR_REQUIRED` lives in the settings (read from the environment) so
    you can turn it on in staging before production. Avoid a waffle switch
    for this if the project uses `WAFFLE_SWITCH_DEFAULT = True`: a switch that
    does not exist yet would be born **on** and demand the second factor from
    everyone without anyone asking (see recipe 8).

!!! tip "\"Remember this browser\""
    `TWO_FACTOR_REMEMBER_COOKIE_AGE` skips the code for N seconds on the same
    browser. Without the setting, the code is asked on every login. Keep the
    cookie `Secure` and `SameSite=Strict`.

Goes well with: axes (recipe 3), magic link (recipe 5) and
[Middleware](../referencia/middleware.md) for the order of the list.

### 5. django-sesame — magic link with scope and expiry

!!! quote "📖 Official documentation"
    <https://django-sesame.readthedocs.io/en/stable/>

Sesame creates a signed token for a user and authenticates whoever arrives
with it in the URL. The guest author gets an e-mail with a link that opens
**their draft**, and nothing else.

```bash
uv add django-sesame
```

```python
# config/settings.py
from datetime import timedelta

AUTHENTICATION_BACKENDS: list[str] = [
    "axes.backends.AxesStandaloneBackend",
    "apps.accounts.backends.EmailOrUsernameBackend",
    "sesame.backends.ModelBackend",
]

SESAME_MAX_AGE: timedelta = timedelta(minutes=30)
AXES_NEVER_LOCKOUT_GET: bool = True
SITE_URL: str = "https://blog.example.com"
```

```python
# apps/blog/review.py
from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from sesame.decorators import authenticate
from sesame.utils import get_query_string

from apps.blog.models import Post


def build_review_link(post: Post) -> str:
    """Build the link a guest author uses to review their own draft.

    The token is scoped to this one post: it does not open any other page,
    and the site base URL comes from settings, never from the request's
    ``Host`` header, which a client controls.

    Args:
        post: The draft to be reviewed.

    Returns:
        An absolute URL carrying a signed, expiring token.
    """
    path = reverse("blog:post-review", kwargs={"pk": post.pk})
    query = get_query_string(post.author.user, scope=f"post-review:{post.pk}")
    return f"{settings.SITE_URL}{path}{query}"


@authenticate(scope="post-review:{pk}")
def post_review(request: HttpRequest, pk: int) -> HttpResponse:
    """Show a draft to its author, authenticated by the link alone.

    The decorator does not log the user in: ``request.user`` is set for
    this request only, so the token never turns into a full session.

    Args:
        request: The request carrying the ``?sesame=`` token.
        pk: The primary key of the post, also part of the token scope.

    Returns:
        The rendered draft, or 404 when the post is not the user's.
    """
    post = get_object_or_404(Post, pk=pk, author__user=request.user)
    return render(request, "blog/post_review.html", {"post": post})
```

The route joins the ones the blog already has, in `apps/blog/urls.py`:
`path("posts/<int:pk>/review/", post_review, name="post-review")`. The
`scope="post-review:{pk}"` is formatted with the URL arguments: the token for
post 5 gets a `403` on post 6.

!!! danger "Without `SESAME_MAX_AGE`, the link lasts forever"
    The default is `None`: the token only dies when the password changes. A
    link forgotten in an inbox becomes a permanent key. Always set a short
    expiry.

!!! warning "Small scope, no session"
    Sesame also has a middleware and a `LoginView` that perform a **full
    login** on the site. That skips the two-factor multi-step login: the
    editor comes in through the link and lands in the system without a code.
    Prefer the decorator with `scope`, which authenticates that view only. If
    you really need the full login, the middleware from recipe 4 catches the
    case (has a device, not verified: back to the login).

!!! warning "An expired link counts as an axes failure"
    Sesame calls `authenticate()`, so each click on an expired link is a
    **failure with no user** for axes. A few late clicks and access by link
    gets locked out. `AXES_NEVER_LOCKOUT_GET = True` solves it: the login form
    is a `POST`, so password protection still holds.

!!! tip "One-time use and e-mail robots"
    `SESAME_ONE_TIME = True` invalidates the token on first use. Before
    turning it on, remember that corporate e-mail filters often **open links**
    to scan them for viruses; the robot may spend the link before the person
    does.

Goes well with: axes (`AXES_NEVER_LOCKOUT_GET`), 2FA (the middleware from
recipe 4) and transactional e-mail ([E-mail and passwords](../referencia/email-senhas.md)).

### 6. django-allauth — closed sign-up, MFA and axes together

!!! quote "📖 Official documentation"
    <https://docs.allauth.org/en/latest/> ·
    MFA: <https://docs.allauth.org/en/latest/mfa/index.html>

Installation and the basic settings are on the
[django-allauth](../libs/allauth.md) page. Here are three production
situations.

```bash
uv add django-allauth "django-axes[ipware]"
```

**Invite-only sign-up.** An adapter that closes sign-up makes allauth render
`account/signup_closed.html` by itself:

```python
# apps/accounts/adapters.py
from allauth.account.adapter import DefaultAccountAdapter
from django.http import HttpRequest


class InviteOnlyAccountAdapter(DefaultAccountAdapter):
    """Close public sign-up; accounts are created by invitation only.

    With sign-up closed, allauth renders ``account/signup_closed.html`` on
    the sign-up route by itself; no custom view is needed.
    """

    def is_open_for_signup(self, request: HttpRequest) -> bool:
        """Refuse every self-service sign-up.

        Args:
            request: The sign-up request.

        Returns:
            Always ``False``.
        """
        return False
```

**Axes on the allauth login.** Allauth calls `authenticate(email=...)` or
`authenticate(username=...)`, and axes cannot find the identifier. The bridge
(adapted from the axes docs) exposes the typed value as `login` and hooks axes
into the view:

```python
# apps/accounts/allauth_axes.py
from allauth.account.forms import LoginForm
from allauth.account.views import LoginView
from axes.decorators import axes_dispatch, axes_form_invalid
from django.utils.decorators import method_decorator


class AxesLoginForm(LoginForm):
    """allauth's login form, exposing the identifier where axes looks for it."""

    def user_credentials(self) -> dict[str, str]:
        """Add a ``login`` key holding the e-mail or username that was typed.

        allauth passes ``email`` or ``username`` to ``authenticate()``;
        axes reads the key named by ``AXES_USERNAME_FORM_FIELD``.

        Returns:
            The credentials allauth builds, plus ``login``.
        """
        credentials = super().user_credentials()
        credentials["login"] = credentials.get("email") or credentials.get(
            "username", ""
        )
        return credentials


@method_decorator(axes_dispatch, name="dispatch")
@method_decorator(axes_form_invalid, name="form_invalid")
class AxesLoginView(LoginView):
    """allauth's login view with axes checking every attempt."""

    form_class = AxesLoginForm
```

```python
# config/settings.py
INSTALLED_APPS += ["allauth", "allauth.account", "allauth.mfa"]

ACCOUNT_ADAPTER: str = "apps.accounts.adapters.InviteOnlyAccountAdapter"
ACCOUNT_LOGIN_METHODS: set[str] = {"email", "username"}
MFA_SUPPORTED_TYPES: list[str] = ["totp", "recovery_codes"]
AXES_USERNAME_FORM_FIELD: str = "login"
```

```python
# config/urls.py
from django.urls import URLPattern, URLResolver, include, path

from apps.accounts.allauth_axes import AxesLoginView

urlpatterns: list[URLPattern | URLResolver] = [
    path("accounts/login/", AxesLoginView.as_view(), name="account_login"),
    path("accounts/", include("allauth.urls")),
]
```

The custom route comes **before** the `include`: Django uses the first match,
and the name `account_login` now points at the view with axes.

!!! danger "Two logins = one hole"
    Installing allauth **and** two-factor-auth creates two doors: the allauth
    login does not ask for the two-factor code. Pick a single flow. If the
    project uses allauth, use `allauth.mfa` (it ships in the package). If it
    already uses two-factor-auth, do not `include("allauth.urls")` wholesale:
    register only the views you use (password reset, e-mail confirmation) and
    point the `account_login` name at the two-factor login.

!!! warning "Settings renamed between versions"
    `ACCOUNT_AUTHENTICATION_METHOD` became `ACCOUNT_LOGIN_METHODS`;
    `ACCOUNT_LOGIN_ATTEMPTS_LIMIT` gave way to `ACCOUNT_RATE_LIMITS`. The old
    name is still read, with a warning, for a while and then disappears.
    Re-read the docs of the version you installed when upgrading.

!!! tip "Double rate limit"
    Allauth has its own attempt limit (`ACCOUNT_RATE_LIMITS`). With axes on
    top, there are two counters and two different messages. Keep axes as the
    source of truth (it has an admin, an unlock command and a log) and use
    allauth's for what axes does not cover, such as e-mail resends.

Goes well with: [django-allauth](../libs/allauth.md), axes (recipe 3).

### 7. django-role-permissions — roles in code

!!! quote "📖 Official documentation"
    <https://django-role-permissions.readthedocs.io/en/stable/>

[Django groups](../referencia/permissions.md) are edited in the admin.
`django-role-permissions` declares roles **in code**, reviewed in a PR, and
creates the `Group` and `Permission` rows underneath.

```bash
uv add django-role-permissions
```

```python
# config/settings.py
INSTALLED_APPS += ["rolepermissions"]

ROLEPERMISSIONS_MODULE: str = "apps.accounts.roles"
```

```python
# apps/accounts/roles.py
from rolepermissions.roles import AbstractUserRole

WRITE_POSTS: dict[str, bool] = {"create_post": True, "edit_own_post": True}
MODERATE_COMMENTS: dict[str, bool] = {"approve_comment": True, "delete_comment": True}


class Writer(AbstractUserRole):
    """Writes and edits their own posts."""

    available_permissions: dict[str, bool] = {**WRITE_POSTS}


class Moderator(AbstractUserRole):
    """Keeps the comment section clean; never touches posts."""

    available_permissions: dict[str, bool] = {**MODERATE_COMMENTS}


class Editor(AbstractUserRole):
    """Does everything a writer and a moderator do, and publishes any post."""

    available_permissions: dict[str, bool] = {
        **WRITE_POSTS,
        **MODERATE_COMMENTS,
        "publish_any_post": True,
    }
```

The question "may they?" is answered in one place:

```python
# apps/accounts/access.py
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import AnonymousUser
from rolepermissions.checkers import has_permission


def can(user: AbstractBaseUser | AnonymousUser, permission: str) -> bool:
    """Answer "may this person do this?" in one place for the whole project.

    ``has_permission`` from django-role-permissions reads the role's
    permissions straight from the database and does not look at
    ``is_active``: a deactivated editor would keep their powers on every
    check that calls it directly. Routing every check through here closes
    that gap once.

    Args:
        user: The user from ``request.user``.
        permission: A permission name declared in ``apps/accounts/roles.py``.

    Returns:
        ``True`` only for an active, authenticated user holding the permission.
    """
    if not user.is_authenticated or not user.is_active:
        return False
    return has_permission(user, permission)
```

In the shell: `assign_role(user, "moderator")` (from `rolepermissions.roles`)
and then `can(user, "approve_comment")` returns `True`.

!!! warning "Deactivating the account does not remove the role"
    `has_permission()` reads the role's permissions straight from the
    database and **does not look** at `is_active`. A deactivated moderator
    still "may" everywhere that calls the library directly. Hence the `can()`
    function: a single point, which is also where the next rule goes ("staff
    only during office hours"), instead of each app reading the matrix its
    own way.

!!! warning "Changed a role? Sync it"
    Changing `available_permissions` does **not** touch people who already
    hold the role: the permissions were copied at `assign_role`. Run
    `python manage.py sync_roles` after the deploy. `--reset_user_permissions`
    reassigns everything and **erases** permissions granted by hand: use it
    knowing that.

!!! tip "Roles are groups"
    Each role becomes a `Group` named in snake_case (`editor`, `moderator`)
    that shows up in the admin next to regular groups. Editing that group by
    hand drifts it from the code. Compose roles by **dict union**
    (`{**WRITE_POSTS, **MODERATE_COMMENTS}`), not inheritance: what each one
    gets stays explicit. And remember that a superuser passes every check
    (`ROLEPERMISSIONS_SUPERUSER_SUPERPOWERS`, default `True`).

Goes well with: [Permissions](../referencia/permissions.md),
`HasPermissionsMixin` on CBVs and the admin protected by 2FA (recipe 4).

### 8. django-waffle — feature flags without scares

!!! quote "📖 Official documentation"
    <https://waffle.readthedocs.io/en/stable/>

The basics of flags, switches and samples are in
[Real-world patterns](../referencia/real-world-patterns.md). Here: how to
name them, which default to use and how to test.

```bash
uv add django-waffle
```

```python
# config/settings.py
INSTALLED_APPS += ["waffle"]

WAFFLE_CREATE_MISSING_SWITCHES: bool = True
WAFFLE_SWITCH_DEFAULT: bool = False
```

`waffle.middleware.WaffleMiddleware` goes into `MIDDLEWARE` (after
`AuthenticationMiddleware`); it writes the cookie for percentage flags.

```python
# apps/blog/features.py
import waffle
from django.http import HttpRequest

NEW_COMMENT_EDITOR: str = "new_comment_editor"
DISABLE_COMMENTS: str = "disable_comments"


def comments_open() -> bool:
    """Tell whether readers may post comments right now.

    ``DISABLE_COMMENTS`` is a kill switch: its name says what turning it on
    does. A switch that does not exist yet reads as off, so the safe state
    (comments open, the normal behaviour) needs no database row.

    Returns:
        ``False`` while the kill switch is on.
    """
    return not waffle.switch_is_active(DISABLE_COMMENTS)


def uses_new_comment_editor(request: HttpRequest) -> bool:
    """Tell whether this request should get the new comment editor.

    A flag, unlike a switch, can be turned on for staff, a group or a
    percentage of visitors; the decision depends on the request.

    Args:
        request: The current request.

    Returns:
        ``True`` when the flag is active for this request.
    """
    return bool(waffle.flag_is_active(request, NEW_COMMENT_EDITOR))
```

```python
# apps/blog/tests/test_features.py
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, TestCase
from waffle.testutils import override_flag, override_switch

from apps.blog.features import (
    DISABLE_COMMENTS,
    NEW_COMMENT_EDITOR,
    comments_open,
    uses_new_comment_editor,
)


class FeatureTests(TestCase):
    """Pin what each flag and switch does when it is on."""

    def test_comments_are_open_by_default(self) -> None:
        """No switch row in the database means comments stay open."""
        self.assertTrue(comments_open())

    @override_switch(DISABLE_COMMENTS, active=True)
    def test_kill_switch_closes_comments(self) -> None:
        """Turning the kill switch on closes the comment form."""
        self.assertFalse(comments_open())

    @override_flag(NEW_COMMENT_EDITOR, active=True)
    def test_flag_enables_new_editor(self) -> None:
        """An active flag serves the new editor to the request."""
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        self.assertTrue(uses_new_comment_editor(request))
```

!!! danger "`WAFFLE_SWITCH_DEFAULT = True` turns on what does not exist yet"
    With `WAFFLE_CREATE_MISSING_SWITCHES` and a `True` default, the first read
    of a switch **creates the row already active**. That works for a "kill
    switch for something new", but becomes a trap the day someone uses a
    switch to gate security (2FA, a limit). Keep the default `False` and name
    the switch after what it does **when on** (`disable_comments`), so the
    "does not exist" state is the safe one.

!!! warning "Tests and the waffle cache"
    Waffle keeps flags and switches in the cache and only invalidates it in
    `transaction.on_commit()`, which **never runs** inside a `TestCase` (the
    transaction is rolled back, not committed). Changing `Switch.objects`
    directly in a test reads a stale value. Use
    `override_switch`/`override_flag`; if you must touch the model, call
    `switch.flush()` after `save()`.

!!! tip "Flags have an expiry date"
    Every flag is born with a date to die. When the feature is stable, delete
    the `if`, the flag in the admin and the test, in the same PR. A forgotten
    flag becomes an `if` nobody knows whether it can still be turned off.

Goes well with: [Real-world patterns](../referencia/real-world-patterns.md)
and templates (`{% load waffle_tags %}` + `{% flag "new_comment_editor" %}`).

## Recap

- **Argon2** first in `PASSWORD_HASHERS`, the old ones behind it; MD5 only in
  the test settings.
- The **custom backend** keeps the `username` field, inherits `ModelBackend`,
  refuses ambiguous identifiers and spends a hash even when there is no user.
- **axes**: backend first, middleware last, real IP only from a header your
  proxy overwrites, and the identifier normalised so the counter resets.
- **2FA** installed is not 2FA required: a middleware with an exemption list
  closes the door for staff.
- **sesame**: always an expiry, a scope per resource, the decorator instead
  of a full login, and `AXES_NEVER_LOCKOUT_GET`.
- **allauth**: one login flow only (`allauth.mfa` or two-factor, never both
  exposed) and the bridge to axes.
- **Roles** in code, synced with `sync_roles`, and checked through a single
  function that looks at `is_active`.
- **waffle**: default off, a name that says what "on" does, and `override_*`
  in tests.

Back to [Recipes](index.md).
