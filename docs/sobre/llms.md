# Usando o guia com IA

Quer pedir ao seu assistente de IA para escrever código Django **no padrão deste
guia** — com tipagem clara, views baseadas em classe, `uv` e zero mágica? Em vez
de explicar tudo em cada conversa, você pode entregar o guia inteiro (ou o
índice dele) em um único arquivo de texto: `llms.txt` e `llms-full.txt`.

!!! quote "Pensa como criança 🧒"
    Imagine chegar em uma biblioteca gigante com um amigo que lê muito rápido.
    O `llms.txt` é o **catálogo na entrada**: diz o nome de cada livro, onde
    ele está e sobre o que fala. O `llms-full.txt` é uma **mochila com todos os
    livros abertos** de uma vez só.

## Caso de uso

Você está construindo um app novo no seu projeto e quer que o Claude Code, o
Cursor, o ChatGPT ou outro assistente siga exatamente as convenções do Django
Survival Guide — não o tutorial antigo da internet cheio de código sem tipo ou
configuração desatualizada.

Entregando `llms.txt` ou `llms-full.txt`, o modelo ganha o contexto certo logo
de cara: versão do Django, estilo de código, arquitetura e receitas de produção.

## Os arquivos

O site publica dois arquivos por idioma, gerados automaticamente a partir da
navegação oficial ([llmstxt.org](https://llmstxt.org/)):

| Arquivo | O que é | Quando usar |
| --- | --- | --- |
| `llms.txt` | Índice leve com título, link e resumo de cada página | Quando a ferramenta busca páginas sob demanda ou você quer economizar contexto |
| `llms-full.txt` | O markdown original de todas as páginas em um único arquivo | Quando o assistente aceita um contexto grande ou você quer anexar tudo de uma vez |

### URLs publicadas

| Idioma | Índice (`llms.txt`) | Guia completo (`llms-full.txt`) |
| --- | --- | --- |
| Português | `https://mauriciobenjamin700.github.io/django-survival-guide/llms.txt` | `https://mauriciobenjamin700.github.io/django-survival-guide/llms-full.txt` |
| English | `https://mauriciobenjamin700.github.io/django-survival-guide/en/llms.txt` | `https://mauriciobenjamin700.github.io/django-survival-guide/en/llms-full.txt` |

!!! warning "O `llms-full.txt` é grande"
    São cerca de 1,5 MB de texto, algo perto de 400 mil tokens: mais do que a
    janela de contexto de muitos modelos. Se o assistente cortar ou recusar o
    arquivo, use o `llms.txt` e peça para ele abrir só as páginas do assunto, ou
    cole apenas as páginas que interessam (cada link do índice abre uma).

!!! tip "Qual idioma escolher?"
    Use o idioma em que você conversa com o assistente. O código dos exemplos é
    o mesmo nos dois — só a prosa e os títulos mudam.

## Usando com cada ferramenta

### Baixar localmente

Para anexar o arquivo ou referenciar direto no projeto, baixe com `curl`:

```bash
curl -O https://mauriciobenjamin700.github.io/django-survival-guide/llms.txt
curl -O https://mauriciobenjamin700.github.io/django-survival-guide/llms-full.txt
```

Para a versão em inglês:

```bash
curl -O https://mauriciobenjamin700.github.io/django-survival-guide/en/llms.txt
curl -O https://mauriciobenjamin700.github.io/django-survival-guide/en/llms-full.txt
```

### Claude Code

Você tem duas opções:

1. **Colar a URL direto no prompt** (útil para consultar o índice):
   peça para ler `https://mauriciobenjamin700.github.io/django-survival-guide/llms.txt`
   e seguir os links relevantes para a tarefa.
2. **Baixar o arquivo e referenciar com `@`**:
   salve `llms.txt` (ou `llms-full.txt`) em uma pasta local e mencione
   `@llms.txt` no prompt. Se quiser, adicione o arquivo ao `.gitignore` para
   não versionar uma cópia estática do site.

### Cursor

1. Abra **Settings → Features → Docs** (ou **Cursor Settings → Indexing & Docs**).
2. Clique em **Add new doc**.
3. Cole a URL do site ou do arquivo `llms.txt` do idioma desejado.
4. No chat, use `@Docs` e selecione a documentação indexada.

### ChatGPT / Claude.ai

1. Baixe `llms-full.txt` (ou `llms.txt`) com o `curl` acima.
2. Anexe o arquivo na conversa (ou nos arquivos de um **Project** / **GPT**).
3. Peça a tarefa dizendo para seguir as convenções e receitas do arquivo anexado.

## Prompts de exemplo

Copie, adapte para o seu projeto e cole no assistente:

### 1. Criar um app de comentários no padrão do guia

```text
Usando o guia em llms.txt como referência, crie um app Django chamado `comments`
com model `Comment` ligado ao `Post`, tipagem completa em Python 3.13+, views
baseadas em classe (CBV), formulário `ModelForm`, URLs com namespace e testes
com `pytest-django`. Siga o mesmo padrão do blog em `example/apps/blog/`.
```

### 2. Revisar uma view contra as receitas de API

```text
Compare a view e o serializer abaixo com a seção de API do guia
(https://mauriciobenjamin700.github.io/django-survival-guide/receitas/api/).
Aponte problemas de permissão, consulta N+1, paginação, validação e contratos
de resposta. Proponha o patch mínimo para corrigir cada ponto.
```

### 3. Montar o settings de segurança do login

```text
Com base na receita de segurança do login
(https://mauriciobenjamin700.github.io/django-survival-guide/receitas/login-security/),
monte o bloco de `settings.py` para proteger o login em produção (cookies
seguros, limite de tentativas, hasher de senha e headers HTTP). Explique o
porquê de cada opção em uma frase.
```

!!! warning "Confira sempre no código e nos testes"
    Os arquivos `llms.txt` e `llms-full.txt` refletem a **última versão
    publicada** do site. Quando houver dúvida, o código rodável em `example/`
    (e a documentação oficial de cada lib) é a fonte da verdade. Modelos de IA
    podem errar imports, opções ou versões — **sempre rode os testes** e o
    linter antes de confiar no código gerado.

## Recap

- `llms.txt` é o **índice leve**; `llms-full.txt` é o **conteúdo inteiro** em
  markdown original.
- Os dois arquivos existem em **PT-BR** e **EN** e seguem a ordem exata da
  navegação do site.
- No **Claude Code**, cole a URL ou referencie o arquivo baixado com `@`; no
  **Cursor**, adicione em Docs; no **ChatGPT/Claude.ai**, anexe o arquivo.
- A IA ajuda a seguir o padrão do guia, mas `example/` manda e **os testes
  precisam passar**.
