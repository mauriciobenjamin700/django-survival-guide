# Receitas: guia de exemplos das bibliotecas

A seção [Bibliotecas do ecossistema](../libs/index.md) explica **o que** cada lib
faz e [Stack de produção](../libs/production-stack.md) mostra **quais andam
juntas**. Esta seção é o próximo passo: **como usar cada uma no dia a dia**, com
exemplos completos sobre o blog do guia e as armadilhas que só aparecem quando a
lib roda em produção.

!!! quote "Pensa como criança 🧒"
    O catálogo de libs é a **lista de ingredientes**. As receitas são o
    **caderno da vó**: a quantidade certa, a ordem de colocar na panela e o aviso
    escrito na margem ("não deixe ferver, senão talha"). Esses avisos vêm de quem
    já errou antes.

## Como ler uma receita

Cada biblioteca segue o mesmo formato:

1. **📖 Documentação oficial**: o link para a fonte. Quando a receita e a doc
   discordarem, a doc oficial manda.
2. **Instalação** com `uv add` e o mínimo de settings.
3. **Exemplo completo**, que você copia e roda no projeto `example/`.
4. **Avisos** (`warning`, `tip`, `danger`) com o que costuma dar errado em
   sistemas reais: ordem de middleware, versão travada, consulta lenta, falha de
   segurança.
5. **Combina com**: as libs que costumam vir junto.

## O mapa das receitas

| Receita | Bibliotecas |
| --- | --- |
| [API](api.md) | DRF, simplejwt, django-filter, drf-spectacular, drf-nested-routers, generic-relations, cors-headers |
| [Segurança do login](login-security.md) | django-axes, django-otp, two-factor-auth, django-sesame, allauth, role-permissions, Argon2, waffle |
| [Background e tempo real](background.md) | Celery, celery-beat, Flower, Channels, channels-redis, Daphne, cache Redis |
| [Dados e auditoria](data-audit.md) | django-reversion, django-dirtyfields, django-import-export, django-taggit |
| [Admin turbinado](admin.md) | django-autocomplete-light, admin-autocomplete-filter, admin-sortable2 |
| [Documentos](documents.md) | pandas, openpyxl, xlsxwriter, WeasyPrint, ReportLab, pypdf, pdfminer.six, pyHanko, docxtpl |
| [Brasil](brazil.md) | django-localflavor, phonenumber-field, python-dateutil, Babel, dinheiro em centavos |
| [Integrações externas](integrations.md) | requests, httpx, tenacity, zeep, django-storages, python-magic |
| [Testes e dev](testing-dev.md) | pytest-django, xdist, model_bakery, factory_boy, time-machine, debug-toolbar, silk, ruff |
| [IA](ai.md) | openai, anthropic, mcp |

!!! tip "Não instale a receita inteira"
    Cada página traz várias libs para o mesmo tema, mas você raramente precisa de
    todas. Comece pelo recurso nativo do Django (veja
    [Use o nativo primeiro](../libs/production-stack.md#use-o-nativo-primeiro)) e
    adicione uma lib quando o problema aparecer.

## Recap

- Catálogo diz **o que** é; receita diz **como** usar e **onde** costuma quebrar.
- Toda receita tem link para a documentação oficial, exemplo completo e avisos
  de quem já usou em produção.
- Escolha pelo problema, não pela lista: nativo primeiro, lib quando precisar.

Comece pela que quase todo projeto tem: a [API](api.md).
