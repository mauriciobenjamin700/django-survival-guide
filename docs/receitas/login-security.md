# Segurança do login: força bruta, 2FA, link mágico e papéis

O [Stack de produção](../libs/production-stack.md#2-seguranca-do-login-axes-2fa-cors)
mostra **quais** libs de login andam juntas e em que ordem entram no settings.
Esta página vai um nível abaixo: como cada uma se comporta **de verdade** em
produção, onde ela morde, e o código que fecha os buracos que nenhuma delas
fecha sozinha.

São oito receitas. Cada uma resolve um problema, e todas usam o blog do
`example/` (`Post`, `Author`, `Tag`, `Comment` e o `User` de `apps/accounts`).

!!! quote "Pensa como criança 🧒"
    Pensa na **portaria de um prédio**. O cofre guarda as chaves embaralhadas
    (Argon2). O porteiro reconhece você pelo nome **ou** pelo apelido (backend
    customizado). Se alguém erra a senha muitas vezes, o porteiro fecha a
    cancela por um tempo (axes). Quem trabalha no prédio mostra crachá **e** um
    código do celular (2FA). O visitante ganha um papel que abre **uma** sala e
    vence em meia hora (link mágico). E cada crachá tem uma cor que diz em que
    andar a pessoa pode entrar (papéis). O interruptor na parede liga a obra
    nova sem chamar o eletricista (feature flag).

## Caso de uso

O blog cresceu. Agora ele tem:

- **editores** que entram no admin e publicam qualquer post;
- **moderadores** que só aprovam comentários;
- **autores convidados** que precisam revisar o rascunho do próprio post sem
  ter (ou lembrar) senha;
- leitores que digitam ora o **e-mail**, ora o **username** no login;
- um robô tentando senhas comuns no `/admin/` toda madrugada;
- um editor de comentários novo, que o time quer ligar primeiro só para a
  equipe.

A pergunta: o que instalar, em que ordem configurar, e o que nenhuma lib faz
por você?

## Receitas

### 1. Argon2 — o hash de senha mais forte que o Django traz

!!! quote "📖 Documentação oficial"
    <https://docs.djangoproject.com/en/6.0/topics/auth/passwords/>

O Django já sabe usar Argon2, só não vem com a dependência. O hasher que
aparece **primeiro** em `PASSWORD_HASHERS` grava as senhas novas; os
seguintes só **conferem** as antigas.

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

Um teste deixa a política fixada, e prova que senha antiga é **regravada** em
Argon2 no primeiro login certo:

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

!!! danger "Nunca tire o hasher antigo da lista"
    A troca só acontece **no login**. Quem não entra há meses ainda tem hash
    PBKDF2 no banco; tirar o `PBKDF2PasswordHasher` da lista tranca essas
    pessoas para fora, sem erro nenhum na tela, só "senha incorreta".

!!! tip "Teste rápido, produção lenta"
    Argon2 é lento **de propósito**, e uma suíte que cria centenas de usuários
    sente isso. No settings **de teste** (e só nele), use
    `PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]`.
    O teste acima continua valendo porque fixa a lista com `override_settings`.

Combina com: [Autenticação](../tutorial/authentication.md) (onde o hash
aparece pela primeira vez) e o backend da receita 2.

### 2. Backend customizado — login por e-mail **ou** username

!!! quote "📖 Documentação oficial"
    <https://docs.djangoproject.com/en/6.0/topics/auth/customizing/>

Um backend de autenticação é uma classe com `authenticate()`. O Django chama
cada item de `AUTHENTICATION_BACKENDS` em ordem até um devolver um usuário.
Sem lib nenhuma:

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

!!! warning "O `email` do `AbstractUser` não é único"
    Duas contas podem ter o mesmo e-mail, e cada uma tem sua senha: não dá para
    adivinhar qual a pessoa quis. Por isso o backend **recusa e registra no
    log** quando acha mais de uma. O conserto de verdade é uma constraint
    `UniqueConstraint(Lower("email"), name="unique_user_email")` no `User`, que
    é só uma migração porque você [trocou o usuário cedo](../tutorial/custom-user.md).

!!! tip "Tempo constante"
    O `set_password()` num usuário vazio quando nada casa não é enfeite: sem
    ele, "e-mail não existe" responde em 1 ms e "senha errada" em 100 ms, e um
    atacante descobre quais e-mails têm conta só medindo o relógio. O próprio
    `ModelBackend` faz o mesmo.

!!! tip "E por telefone?"
    A ideia é a mesma: normalize o que a pessoa digitou para **E.164** antes da
    busca (`+5511987654321`), exatamente como o campo grava. O helper está na
    receita de telefone da página [Brasil](brazil.md).

Combina com: axes (receita 3), que precisa saber que `ana@exemplo.com` e
`ana` são a **mesma** conta.

### 3. django-axes (+ django-ipware) — bloqueio por força bruta

!!! quote "📖 Documentação oficial"
    <https://django-axes.readthedocs.io/en/latest/> ·
    ipware: <https://pypi.org/project/django-ipware/>

O axes conta as falhas de `authenticate()` e, passado o limite, recusa
tentativas até o tempo de espera vencer. O extra `[ipware]` traz a lib que
descobre o IP real do cliente.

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

O `AxesMiddleware` entra **no fim** de `MIDDLEWARE` (a lista completa está na
receita 4). Os dois callables apontam para este módulo:

```python
# apps/accounts/lockout.py
from http import HTTPStatus

from django.contrib.auth import get_user_model
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render

LOCKOUT_MESSAGE: str = (
    "Acesso bloqueado temporariamente por excesso de tentativas. "
    "Tente de novo mais tarde."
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

Para destravar alguém na mão: `python manage.py axes_reset_username ana`.

!!! warning "Duas ordens que importam"
    `AxesStandaloneBackend` é o **primeiro** de `AUTHENTICATION_BACKENDS`: ele
    recusa quem está bloqueado antes de qualquer backend gastar um hash.
    `AxesMiddleware` é o **último** de `MIDDLEWARE`: ele só desenha a resposta
    de bloqueio, na volta, depois que o backend já recusou.

!!! warning "Bloquear por usuário ou por IP?"
    Por **IP**, um escritório inteiro atrás de um NAT é bloqueado junto, e um
    ataque distribuído (um IP por tentativa) passa reto. Por **usuário**, o
    ataque distribuído é barrado, mas qualquer pessoa pode travar a conta de
    outra errando de propósito. Escolha conscientemente. Com só `"username"`,
    o axes avisa `axes.W006` (sem IP, trocar de User-Agent driblaria o
    limite); com **um** parâmetro só, o axes soma as falhas do usuário em
    todas as linhas, e o aviso não se aplica: daí o `SILENCED_SYSTEM_CHECKS`.
    Teste o seu caso antes de silenciar.

!!! danger "Atrás de proxy, o IP mente"
    Sem configurar nada, o axes usa `REMOTE_ADDR`, que atrás de nginx é o IP
    **do nginx**: bloquear "um IP" bloqueia o site inteiro. E não basta ligar
    `X-Forwarded-For`: o cliente pode mandar esse cabeçalho já preenchido, o
    proxy só **acrescenta** ao que veio, e o atacante escolhe com que IP será
    contado. Use um cabeçalho que o **seu** proxy sobrescreve a cada requisição
    (`proxy_set_header X-Real-IP $remote_addr;` no nginx) ou diga quantos
    proxies existem com `AXES_IPWARE_PROXY_COUNT`. Só ligue isso quando o
    proxy realmente existir; sem ele, o cabeçalho vem do cliente.

!!! warning "O que o axes guarda no banco"
    Cada falha vira um `AccessAttempt` com o POST da tentativa, visível no
    admin. O axes mascara a senha e os nomes de `AXES_SENSITIVE_PARAMETERS`.
    Formulários em etapas (como o login do two-factor) prefixam os campos
    (`auth-username`, `auth-password`): confira no admin que nada sai em texto
    claro e liste os nomes prefixados.

!!! tip "Três settings que evitam surpresa"
    - `AXES_USERNAME_CALLABLE`: com o backend da receita 2, sem ele `ana@...`
      e `ana` ganham **dois** contadores, e o acerto zera o errado.
    - `AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT = False`: senão cada
      tentativa durante o bloqueio **reinicia** o relógio, e o "tente em 15
      minutos" vira mentira.
    - `AXES_USE_ATTEMPT_EXPIRATION = True`: cada falha vence sozinha, o que dá
      a regra "5 erros em 15 minutos" em vez de "15 minutos sem errar".

!!! warning "Bloqueio progressivo (`AXES_LOCKOUT_TIERS`)"
    O axes 9 aceita degraus de bloqueio (5 erros → 5 min, 10 → 1 h...) com
    `LockoutTier`, e a doc sugere importar `from axes.conf import LockoutTier`
    **dentro do settings**. No axes 9.1.0 isso quebra o boot
    (`AttributeError: ... AXES_ACCESS_FAILURE_LOG_PER_USER_LIMIT`), porque
    `axes.conf` lê o settings enquanto ele ainda está sendo carregado. Até a
    sua versão resolver, fique com tempo fixo ou use um callable em
    `AXES_COOLOFF_TIME` que calcula o tempo a partir do histórico.

Combina com: backend customizado (receita 2), 2FA (receita 4), link mágico
(receita 5) e allauth (receita 6, que precisa de uma ponte).

### 4. django-otp + django-two-factor-auth — segundo fator obrigatório

!!! quote "📖 Documentação oficial"
    django-otp: <https://django-otp-official.readthedocs.io/en/stable/> ·
    two-factor-auth: <https://django-two-factor-auth.readthedocs.io/en/stable/>

O `django-otp` é o motor (dispositivos TOTP, códigos de backup,
`request.user.is_verified()`); o `django-two-factor-auth` entrega as telas:
login em etapas, cadastro com QR code, códigos de backup.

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

O login passa a morar em `/account/login/` e o cadastro do autenticador em
`/account/two_factor/setup/`. Falta a peça que **nenhuma das duas libs traz**:
obrigar o cadastro.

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

!!! danger "Instalar 2FA não obriga ninguém a usar"
    Com as duas libs instaladas, um editor **sem dispositivo** entra só com a
    senha, e o `AdminSiteOTPRequired` simplesmente não o deixa ver o admin,
    sem dizer o que fazer. O middleware acima é o que transforma "2FA
    disponível" em "2FA obrigatório para a equipe": sem dispositivo, vai para
    o cadastro; com dispositivo mas sem verificar, volta ao login completo.

!!! warning "Middleware, não mixin"
    O `OTPRequiredMixin` e o `@otp_required` existem, mas protegem **uma** view
    por vez. A view que alguém esquecer de decorar vira um furo silencioso. Um
    middleware cobre todas, inclusive as que ainda não foram escritas.

!!! warning "A lista de isenções evita o loop"
    O login, o cadastro, o QR code e o logout **têm** de passar, senão o
    middleware manda para o setup, que manda para o setup... Requisição de API
    recebe `403` com JSON em vez de redirect: um `fetch` que recebe `302` para
    uma página HTML quebra de um jeito difícil de depurar.

!!! tip "Ligue por setting, não por switch"
    `TWO_FACTOR_REQUIRED` mora no settings (lido do ambiente) para ligar em
    homologação antes de produção. Evite um switch do waffle para isso se o
    projeto usar `WAFFLE_SWITCH_DEFAULT = True`: um switch que ainda não existe
    nasceria **ligado** e cobraria o segundo fator de todo mundo sem ninguém
    pedir (ver receita 8).

!!! tip "\"Lembrar este navegador\""
    `TWO_FACTOR_REMEMBER_COOKIE_AGE` pula o código por N segundos no mesmo
    navegador. Sem o setting, o código é pedido em todo login. Deixe o cookie
    `Secure` e `SameSite=Strict`.

Combina com: axes (receita 3), link mágico (receita 5) e
[Middleware](../referencia/middleware.md) para a ordem da lista.

### 5. django-sesame — link mágico com escopo e validade

!!! quote "📖 Documentação oficial"
    <https://django-sesame.readthedocs.io/en/stable/>

O sesame gera um token assinado para um usuário e autentica quem chega com
ele na URL. O autor convidado recebe por e-mail um link que abre **o
rascunho dele**, e só isso.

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

A rota entra junto das que o blog já tem, em `apps/blog/urls.py`:
`path("posts/<int:pk>/review/", post_review, name="post-review")`. O
`scope="post-review:{pk}"` é formatado com os argumentos da URL: o token do
post 5 recebe `403` no post 6.

!!! danger "Sem `SESAME_MAX_AGE`, o link vale para sempre"
    O padrão é `None`: o token só morre quando a senha muda. Um link esquecido
    numa caixa de e-mail vira uma chave permanente. Sempre defina uma
    validade curta.

!!! warning "Escopo pequeno, nada de sessão"
    O sesame também tem um middleware e uma `LoginView` que fazem **login
    completo** no site. Isso pula o login em etapas do two-factor: o editor
    entra pelo link e cai no sistema sem código. Prefira o decorator com
    `scope`, que autentica só aquela view. Se precisar mesmo do login
    completo, o middleware da receita 4 pega esse caso (tem dispositivo, não
    está verificado: volta para o login).

!!! warning "Link vencido conta como falha no axes"
    O sesame chama `authenticate()`, então cada clique num link vencido é uma
    **falha sem usuário** para o axes. Poucos cliques atrasados e o acesso por
    link fica bloqueado. `AXES_NEVER_LOCKOUT_GET = True` resolve: o
    formulário de login é `POST`, então a proteção da senha continua valendo.

!!! tip "Uso único e os robôs do e-mail"
    `SESAME_ONE_TIME = True` invalida o token no primeiro uso. Antes de ligar,
    lembre que filtros de e-mail corporativo costumam **abrir os links** para
    checar vírus; o robô pode gastar o link antes da pessoa.

Combina com: axes (`AXES_NEVER_LOCKOUT_GET`), 2FA (o middleware da receita 4)
e e-mail transacional ([E-mail e senhas](../referencia/email-senhas.md)).

### 6. django-allauth — cadastro fechado, MFA e axes juntos

!!! quote "📖 Documentação oficial"
    <https://docs.allauth.org/en/latest/> ·
    MFA: <https://docs.allauth.org/en/latest/mfa/index.html>

A instalação e as settings básicas estão na página
[django-allauth](../libs/allauth.md). Aqui ficam três situações de
produção.

```bash
uv add django-allauth "django-axes[ipware]"
```

**Cadastro só por convite.** Um adapter que fecha o signup faz o allauth
renderizar `account/signup_closed.html` sozinho:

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

**axes no login do allauth.** O allauth chama `authenticate(email=...)` ou
`authenticate(username=...)`, e o axes não acha o identificador. A ponte
(adaptada da doc do axes) expõe o valor digitado como `login` e liga o axes
na view:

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

A rota própria vem **antes** do `include`: o Django usa a primeira que casa,
e o nome `account_login` passa a apontar para a view com axes.

!!! danger "Dois logins = um furo"
    Instalar allauth **e** two-factor-auth cria duas portas: o login do
    allauth não pede o código do two-factor. Escolha um fluxo só. Se o projeto
    usa allauth, use o `allauth.mfa` (já vem no pacote). Se já usa
    two-factor-auth, não faça `include("allauth.urls")` inteiro: registre só
    as views que usa (reset de senha, confirmação de e-mail) e aponte o nome
    `account_login` para o login do two-factor.

!!! warning "Settings renomeadas entre versões"
    `ACCOUNT_AUTHENTICATION_METHOD` virou `ACCOUNT_LOGIN_METHODS`;
    `ACCOUNT_LOGIN_ATTEMPTS_LIMIT` deu lugar a `ACCOUNT_RATE_LIMITS`. O nome
    antigo continua sendo lido com aviso por um tempo e depois some. Releia a
    doc da versão que você instalou ao atualizar.

!!! tip "Rate limit duplo"
    O allauth tem limite próprio de tentativas (`ACCOUNT_RATE_LIMITS`). Com o
    axes junto, são dois contadores e duas mensagens diferentes. Deixe o axes
    como fonte da verdade (ele tem admin, comando de destravar e log) e use o
    do allauth para o que o axes não cobre, como reenvio de e-mail.

Combina com: [django-allauth](../libs/allauth.md), axes (receita 3).

### 7. django-role-permissions — papéis no código

!!! quote "📖 Documentação oficial"
    <https://django-role-permissions.readthedocs.io/en/stable/>

Os [grupos do Django](../referencia/permissions.md) são editados no admin.
O `django-role-permissions` declara os papéis **em código**, revisado em PR,
e cria os `Group` e `Permission` por baixo.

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

A pergunta "pode?" é respondida num lugar só:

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

No shell: `assign_role(user, "moderator")` (de `rolepermissions.roles`) e
depois `can(user, "approve_comment")` devolve `True`.

!!! warning "Desativar a conta não tira o papel"
    `has_permission()` lê as permissões do papel direto do banco e **não olha**
    `is_active`. Um moderador desligado continua "podendo" em todo lugar que
    chama a lib direto. Por isso a função `can()`: um ponto só, que também é
    onde entra a próxima regra ("staff só no horário comercial"), em vez de
    cada app ler a matriz do seu jeito.

!!! warning "Mudou o papel? Sincronize"
    Alterar `available_permissions` **não** mexe em quem já tem o papel: as
    permissões foram copiadas no `assign_role`. Rode
    `python manage.py sync_roles` depois do deploy. O
    `--reset_user_permissions` reatribui tudo e **apaga** permissão dada à mão:
    use sabendo disso.

!!! tip "Papéis são grupos"
    Cada papel vira um `Group` com o nome em snake_case (`editor`,
    `moderator`), que aparece no admin ao lado dos grupos normais. Editar esse
    grupo na mão dessincroniza do código. Componha papéis por **união de
    dicionários** (`{**WRITE_POSTS, **MODERATE_COMMENTS}`), não por herança:
    fica explícito o que cada um ganha. E lembre que superusuário passa em
    tudo (`ROLEPERMISSIONS_SUPERUSER_SUPERPOWERS`, padrão `True`).

Combina com: [Permissões](../referencia/permissions.md), `HasPermissionsMixin`
nas CBVs e o admin protegido pelo 2FA (receita 4).

### 8. django-waffle — feature flags sem susto

!!! quote "📖 Documentação oficial"
    <https://waffle.readthedocs.io/en/stable/>

O básico de flag, switch e sample está em
[Padrões do mundo real](../referencia/real-world-patterns.md). Aqui, como
nomear, qual default usar e como testar.

```bash
uv add django-waffle
```

```python
# config/settings.py
INSTALLED_APPS += ["waffle"]

WAFFLE_CREATE_MISSING_SWITCHES: bool = True
WAFFLE_SWITCH_DEFAULT: bool = False
```

O `waffle.middleware.WaffleMiddleware` entra em `MIDDLEWARE` (depois do
`AuthenticationMiddleware`); ele grava o cookie das flags por porcentagem.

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

!!! danger "`WAFFLE_SWITCH_DEFAULT = True` liga o que ainda não existe"
    Com `WAFFLE_CREATE_MISSING_SWITCHES` e default `True`, o primeiro acesso a
    um switch **cria a linha já ativa**. Funciona para "kill switch de coisa
    nova", mas vira armadilha no dia em que alguém usa um switch para gatear
    segurança (2FA, um limite). Deixe o default `False` e nomeie o switch pelo
    que ele faz **ligado** (`disable_comments`), para o estado "não existe"
    ser o seguro.

!!! warning "Testes e o cache do waffle"
    O waffle guarda flags e switches no cache e só invalida no
    `transaction.on_commit()`, que **nunca roda** dentro de um `TestCase`
    (a transação é desfeita, não commitada). Mudar `Switch.objects` direto no
    teste lê valor velho. Use `override_switch`/`override_flag`; se precisar
    mexer no model, chame `switch.flush()` depois do `save()`.

!!! tip "Flag tem prazo"
    Toda flag nasce com data para morrer. Quando a feature estabilizar, apague
    o `if`, a flag do admin e o teste, no mesmo PR. Flag esquecida vira um
    `if` que ninguém sabe se ainda pode desligar.

Combina com: [Padrões do mundo real](../referencia/real-world-patterns.md) e
os templates (`{% load waffle_tags %}` + `{% flag "new_comment_editor" %}`).

## Recap

- **Argon2** primeiro em `PASSWORD_HASHERS`, os antigos atrás; MD5 só no
  settings de teste.
- O **backend próprio** mantém o campo `username`, herda `ModelBackend`,
  recusa identificador ambíguo e gasta um hash mesmo sem usuário.
- **axes**: backend em primeiro, middleware no fim, IP real só com um
  cabeçalho que o seu proxy sobrescreve, e o identificador normalizado para o
  contador zerar.
- **2FA** instalado não é 2FA obrigatório: um middleware com lista de isenções
  fecha a porta para a equipe.
- **sesame**: validade sempre, escopo por recurso, decorator em vez de login
  completo, e `AXES_NEVER_LOCKOUT_GET`.
- **allauth**: um fluxo de login só (`allauth.mfa` ou two-factor, nunca os
  dois expostos) e a ponte para o axes.
- **Papéis** em código, sincronizados com `sync_roles`, e checados por uma
  função só que olha `is_active`.
- **waffle**: default desligado, nome que diz o que o "ligado" faz, e
  `override_*` nos testes.

Voltar para [Receitas](index.md).
