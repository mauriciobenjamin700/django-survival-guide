# Using the guide with AI

Want to ask your AI assistant to write Django code **in this guide's style** —
with clear typing, class-based views, `uv`, and zero magic? Instead of
re-explaining every rule in each chat, you can hand over the whole guide (or its
index) in a single text file: `llms.txt` and `llms-full.txt`.

!!! quote "Think like a child 🧒"
    Imagine walking into a huge library with a friend who reads super fast.
    `llms.txt` is the **catalog at the front desk**: it tells you the name of
    each book, where it sits, and what it covers. `llms-full.txt` is a
    **backpack with every book laid open** at once.

## Use case

You are building a new app in your project and want Claude Code, Cursor,
ChatGPT, or another assistant to follow the exact conventions of the Django
Survival Guide — not an outdated internet tutorial full of untyped snippets and
old settings.

By giving it `llms.txt` or `llms-full.txt`, the model gets the right context
right away: Django version, coding style, architecture, and production recipes.

## The files

The site publishes two files per language, generated automatically from the
official navigation ([llmstxt.org](https://llmstxt.org/)):

| File | What it is | When to use it |
| --- | --- | --- |
| `llms.txt` | Lightweight index with title, link, and summary for each page | When the tool fetches pages on demand or you want to save context |
| `llms-full.txt` | The original markdown of every page in a single file | When the assistant accepts a large context or you want to attach everything at once |

### Published URLs

| Language | Index (`llms.txt`) | Full guide (`llms-full.txt`) |
| --- | --- | --- |
| Portuguese | `https://mauriciobenjamin700.github.io/django-survival-guide/llms.txt` | `https://mauriciobenjamin700.github.io/django-survival-guide/llms-full.txt` |
| English | `https://mauriciobenjamin700.github.io/django-survival-guide/en/llms.txt` | `https://mauriciobenjamin700.github.io/django-survival-guide/en/llms-full.txt` |

!!! warning "`llms-full.txt` is big"
    It is about 1.5 MB of text, close to 400 thousand tokens: more than the
    context window of many models. If the assistant truncates or refuses the
    file, use `llms.txt` and ask it to open only the pages on the topic, or paste
    just the pages you need (each link in the index opens one).

!!! tip "Which language should I pick?"
    Use the language you talk to the assistant in. The example code is the same
    in both — only the prose and titles change.

## Using it with each tool

### Download locally

To attach the file or reference it inside your project, download it with `curl`:

```bash
curl -O https://mauriciobenjamin700.github.io/django-survival-guide/en/llms.txt
curl -O https://mauriciobenjamin700.github.io/django-survival-guide/en/llms-full.txt
```

For the Portuguese version:

```bash
curl -O https://mauriciobenjamin700.github.io/django-survival-guide/llms.txt
curl -O https://mauriciobenjamin700.github.io/django-survival-guide/llms-full.txt
```

### Claude Code

You have two options:

1. **Paste the URL straight into the prompt** (great for the index):
   ask it to read `https://mauriciobenjamin700.github.io/django-survival-guide/en/llms.txt`
   and follow the links relevant to the task.
2. **Download the file and reference it with `@`**:
   save `llms.txt` (or `llms-full.txt`) in a local folder and mention
   `@llms.txt` in your prompt. Add it to `.gitignore` if you do not want to
   commit a static snapshot of the site.

### Cursor

1. Open **Settings → Features → Docs** (or **Cursor Settings → Indexing & Docs**).
2. Click **Add new doc**.
3. Paste the URL of the site or the `llms.txt` file for your preferred language.
4. In chat, use `@Docs` and pick the indexed documentation.

### ChatGPT / Claude.ai

1. Download `llms-full.txt` (or `llms.txt`) using the `curl` commands above.
2. Attach the file to the conversation (or to a **Project** / **GPT**).
3. Ask your question and tell it to follow the conventions and recipes in the
   attached file.

## Example prompts

Copy, adapt to your project, and paste into your assistant:

### 1. Build a comments app in the guide's style

```text
Using the guide in llms.txt as reference, create a Django app called `comments`
with a `Comment` model linked to `Post`, full Python 3.13+ type hints,
class-based views (CBVs), a `ModelForm`, namespaced URLs, and `pytest-django`
tests. Follow the same structure as the blog in `example/apps/blog/`.
```

### 2. Review a view against the API recipes

```text
Compare the view and serializer below against the guide's API recipe
(https://mauriciobenjamin700.github.io/django-survival-guide/en/receitas/api/).
Call out issues with permissions, N+1 queries, pagination, validation, and
response contracts. Propose the minimal patch to fix each item.
```

### 3. Build login security settings

```text
Based on the login security recipe
(https://mauriciobenjamin700.github.io/django-survival-guide/en/receitas/login-security/),
write the `settings.py` block to harden login in production (secure cookies,
rate limiting, password hasher, and HTTP headers). Explain why each setting
matters in one sentence.
```

!!! warning "Always verify with the code and tests"
    `llms.txt` and `llms-full.txt` reflect the **latest published version** of
    the site. When in doubt, the runnable code in `example/` (and each
    library's official docs) is the source of truth. AI models can hallucinate
    imports, options, or versions — **always run the tests** and linter before
    trusting generated code.

## Recap

- `llms.txt` is the **lightweight index**; `llms-full.txt` is the **entire
  guide** in raw markdown.
- Both files are published in **PT-BR** and **EN** and match the exact order
  of the site navigation.
- In **Claude Code**, paste the URL or reference the downloaded file with `@`;
  in **Cursor**, add it under Docs; in **ChatGPT/Claude.ai**, attach the file.
- AI helps follow the guide's conventions, but `example/` wins and **the tests
  must pass**.
