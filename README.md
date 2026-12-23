# Retriv

Intelligent Knowledge Retrieval Powered by Hybrid RAG.

A production-oriented knowledge base that combines BM25 keyword search, vector retrieval, reranking, and RAG to deliver context-aware answers.

Choices made along the way are in `docs/decisions.md`; what broke and how it was fixed is in `STATUSLOG.md`; where each milestone stands is in [docs/milestones.md](docs/milestones.md).

[![CI](https://github.com/madhvi-n/knowledge-retrieval-system/actions/workflows/ci.yml/badge.svg)](https://github.com/madhvi-n/knowledge-retrieval-system/actions/workflows/ci.yml) [![CodeQL](https://github.com/madhvi-n/knowledge-retrieval-system/actions/workflows/github-code-scanning/codeql/badge.svg?branch=main)](https://github.com/madhvi-n/knowledge-retrieval-system/actions/workflows/github-code-scanning/codeql) ![Python](https://img.shields.io/badge/python-3.12-blue) ![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688) ![React](https://img.shields.io/badge/React-19%20%2B%20Vite-61dafb) ![Postgres](https://img.shields.io/badge/Postgres-16-336791) ![Models](https://img.shields.io/badge/LLM-Claude%20%7C%20Gemini%20%7C%20Azure%20OpenAI-7c3aed)

<p align="center">
  <img src="docs/images/login.png" alt="Retriv sign-in page" width="49%">
  <img src="docs/images/ask-page-query-docs.png" alt="Retriv Ask page with answer and Sources panel" width="49%">
</p>

More screenshots in [docs/images](docs/images).

---

## Contents

- [Code layout](#code-layout)
- [Architecture](#architecture)
- [Screenshots](docs/snapshots.md)
- [Run](#run)
- [Run without Docker (local testing)](#run-without-docker-local-testing)
- [Sign-in and permissions](#sign-in-and-permissions)
- [The web app](#the-web-app)
- [Documents and ingestion](#documents-and-ingestion)
- [Asking questions](#asking-questions)
- [Try the retrieval core](#try-the-retrieval-core)
- [Evals: is retrieval good enough?](#evals-is-retrieval-good-enough)
- [Azure, security and operating it](#azure-security-and-operating-it)
- [Test](#test)
- [Configure](#configure)
- [Dependencies](#dependencies)

---


## Code layout

- `api/`: the FastAPI app (routes, auth, permissions, settings store).
- `worker/`: the background ingestion worker.
- `db/`: models and migrations.
- `rag/`: retrieval and answering logic (chunking, search backends, rerank, answer, evidence, memory, model providers, retrieval settings, the pipeline that ties them together).
- `core/`: shared platform pieces (the parsing sandbox, file stores, telemetry, pricing, the CLI).
- `evals/`: the quality gate. `tests/`: all tests. `web/`: the React app.

## Architecture

The browser talks only to the web container (nginx), which proxies `/api` to the API. The API checks who you are and
what you may read, searches, and streams an answer. A separate worker turns uploaded files into searchable passages.
Postgres holds all state; Redis holds only the answer cache and rate-limit counters.

```mermaid
flowchart TB
    user(["Browser"])

    subgraph app["Retriv (Docker Compose on the VM)"]
        web["web<br/>nginx + React app<br/>proxies /api"]
        api["api<br/>FastAPI<br/>auth, permissions, ask, admin"]
        worker["worker<br/>parses, splits, embeds, indexes"]
        pg[("Postgres<br/>users, grants, documents, jobs,<br/>conversations, usage, audit, settings")]
        redis[("Redis<br/>answer cache,<br/>rate limits")]
        data[("appdata volume<br/>uploaded files + search index<br/>FAISS and BM25")]
    end

    subgraph models["Model providers"]
        answer["Answer model<br/>Claude or Gemini<br/>(backup: Azure OpenAI)"]
        embed["Embeddings<br/>local Hugging Face,<br/>Gemini or Azure OpenAI"]
        ocr["Azure Document Intelligence<br/>OCR for scanned PDFs<br/>(optional)"]
    end

    otel[("OTLP collector<br/>traces + metrics<br/>(optional)")]

    user --> web --> api
    api --> pg
    api --> redis
    api --> data
    api --> answer
    api --> embed
    worker --> pg
    worker --> data
    worker --> embed
    worker -.-> ocr
    api -.-> otel
    worker -.-> otel
```

Retrieval, answering and the model providers live in `rag/`, behind two small interfaces (a search backend and a
model provider), so swapping them is a setting, not a rewrite. The same code runs on a laptop and on the VM.
The Azure services that could replace each piece (AI Search, Blob Storage, Service Bus) exist behind the same interfaces
and are tested against stand-ins, but they are a design reference and are not deployed; the deployment is this stack on
an Azure VM (see [docs/deployment.md](docs/deployment.md) and [docs/azure.md](docs/azure.md)).

### How a question is answered

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant API as API (POST /api/ask)
    participant Perm as Permissions
    participant Cache as Redis cache
    participant Search as Search (FAISS + BM25)
    participant Model as Answer model

    User->>API: Question (and optional collection scope)
    API->>API: Session, CSRF, rate limits, collection budget
    API->>Perm: Which collections may this user read?
    Perm-->>API: Readable collection ids
    API->>Cache: Look up (question, readable collections, index version)
    alt Cached
        Cache-->>API: Saved answer
    else Not cached
        API->>Search: Meaning search and keyword search, readable collections only
        Search-->>API: Two ranked lists
        API->>API: Merge with reciprocal rank fusion
        opt Rerank on
            API->>API: Re-score candidates from stored vectors
        end
        alt Nothing relevant enough
            API-->>User: "The documents don't cover this" (the model is never called)
        else Passages found
            API->>Model: Instructions + fenced passages + recent turns
            Model-->>API: Answer text, streamed
            Note over API,Model: If the first word takes over 10 s or it fails, a backup model answers
            API->>API: Check every [n] cites a retrieved passage
        end
    end
    API-->>User: NDJSON stream: stages, sources, answer text, done
    API->>API: Store the message, usage and cost, and write the audit trail
```

### How a document becomes searchable

```mermaid
flowchart LR
    up["Editor uploads<br/>PDF, Word, PowerPoint,<br/>Excel, HTML, Markdown, text"] --> check["API checks<br/>type from content,<br/>size, duplicates"]
    check --> store["Store the file<br/>and queue a job in Postgres"]
    store --> claim["Worker claims the job<br/>(SELECT ... FOR UPDATE<br/>SKIP LOCKED)"]
    claim --> read["Read in a locked-down<br/>subprocess: no secrets,<br/>time and memory limits"]
    read -- "scanned pages" --> ocr["OCR<br/>(if configured)"]
    read --> split["Split into passages<br/>512 tokens, 64 overlap"]
    ocr --> split
    split --> embed["Embed in batches"]
    embed --> index["Write to the search index"]
    index --> swap["New version replaces the old<br/>only now, so answers never go missing"]
    read -- "damaged, password-protected,<br/>no text, too slow" --> fail["Failed with a plain-English reason;<br/>retry with Re-index"]
```

### How it gets deployed

```mermaid
flowchart LR
    push["Merge to main"] --> ci["CI<br/>lint, tests, evals gate,<br/>browser tests, secret + image scans"]
    ci --> tag["Push a vX.Y.Z tag"]
    tag --> build["Build API and web images<br/>Trivy scan, push to GHCR"]
    build --> approve["Approve the deploy<br/>(production environment)"]
    approve --> ssh["ssh with the deploy key<br/>(no Azure sign-in)"]
    ssh --> deploy["retriv.sh deploy<br/>backup, pull images by digest,<br/>start, health check"]
    deploy -- "health check fails" --> back["Previous release<br/>starts again"]
    deploy -- "healthy" --> release["GitHub Release<br/>for the tag"]
```

The deploy needs a one-time deploy user and key on the VM, stored as GitHub secrets; see [docs/deployment.md](docs/deployment.md).

## Run

With Docker (on a Mac: `brew install colima docker docker-compose`, then `colima start`; use `docker-compose` or `docker compose`, whichever you have):

```bash
cp .env.example .env
echo "SECRET_KEY=$(openssl rand -hex 32)" >> .env
echo "TOTP_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')" >> .env
# no Gemini key yet? set MODEL_PROVIDER=fake in .env (an offline stand-in, not a real model)
docker-compose up --build

# create the first admin (asks for a password; there is no default account), a collection, and some documents
docker-compose run --rm -v "$PWD/docs-to-load:/docs:ro" api \
  python -m api.dev_seed --email you@example.com --name "Your Name" --collection Handbook /docs/*.pdf
```

- Open http://localhost:5173 and sign in. The worker indexes the files you seeded; add more from the Documents page.
- API: http://localhost:8000/api/health (docs at `/api/docs` outside production). The web container proxies `/api` to the API.
- The `api` container applies migrations on start, and the worker waits until it is healthy.
- Only the first admin needs the seed command. Everything else is done in the app. For a script, add `--password-stdin` and pipe the password in.

## Run without Docker (local testing)

Needs Python 3.12 with the dependencies installed (see Test), Node, and a local Postgres 16.

```bash
createdb retriv
cp .env.example .env
# edit .env: DATABASE_URL=postgresql+psycopg://<you>@localhost:5432/retriv
#            COOKIE_SECURE=false, SECRET_KEY, TOTP_ENCRYPTION_KEY (see Run), GEMINI_API_KEY=<your key>
set -a; . ./.env; set +a                  # the model keys are read from the environment

.venv/bin/alembic upgrade head
.venv/bin/python -m api.dev_seed --email you@example.com --name "You" --collection Handbook path/to/*.pdf
.venv/bin/python -m worker.main           # terminal 2: indexes the queued files
.venv/bin/uvicorn api.main:app --port 8000   # terminal 3
cd web && npm ci && npm run dev           # terminal 4, then open http://localhost:5173
```

`api.dev_seed` asks for a password (there is no default account), creates the admin and a collection, and queues the files; run it again to add more. It refuses to run in production. Redis is optional here: without it, rate limits are skipped and answers are not cached. To try the offline stand-in instead of Gemini, set `MODEL_PROVIDER=fake`.

## Sign-in and permissions

Accounts live in the app. Admins invite users (the API returns a one-time setup link, shown once, valid 24 hours), give each a role, and group them into teams. Each collection lists who can read and who can edit it. A collection is the unit of access and a document lives in exactly one collection, so permissions are set once per collection (Collections page, admins) while files are added inside it (Documents page, editors); see [docs/features.md](docs/features.md#collections-and-documents).

| Role | Can |
| --- | --- |
| Reader | Read the collections they were granted (directly or through a team) |
| Editor | Also edit collections they hold an edit grant on |
| Admin | Everything, including users, teams, collections and access |

- Passwords: at least 12 characters, not a common password, not containing your name or email. Stored with Argon2id.
- Sessions: HttpOnly, Secure, SameSite=Strict cookie; 8 hours idle, 7 days at most. State-changing requests also need the `X-CSRF-Token` header (returned by sign-in and `GET /api/me`).
- Five failed sign-ins lock the account for 15 minutes. Optional two-step codes from an authenticator app.
- A collection a user cannot read looks exactly like one that does not exist (404). All access decisions are made in `api/permissions.py`.

## The web app

React 19 + TypeScript + Vite in `web/`. Sign in, ask questions and see the passages behind each answer, in a light or dark theme, on a desktop or a phone.

```bash
cd web
npm ci
npm run dev          # http://localhost:5173, proxies /api to http://localhost:8000 (set API_URL to change)
npm test             # unit and component tests (Vitest)
npx playwright install chromium   # once
npm run e2e          # browser tests in light, dark and phone width; the API is simulated
npm run e2e:full     # the real thing: Postgres + API + worker + web, offline stand-in model (needs a local Postgres)
npm run build && npm run size     # production build; fails if the first load is over 250 KB gzipped
```

- **Ask page:** streamed answers with stages while waiting, numbered citations that select the passage in the Sources panel (the supporting sentence is highlighted), a "Why this passage was used" breakdown, final order or before reranking, conversation history (search, rename, delete), a composer with collection scope, a stop button, thumbs up and down with reasons, Regenerate, and a distinct state when the documents don't cover the question.
- **Documents:** pick a collection; editors drag files in or choose them and watch each one go through reading, splitting, embedding and saving until it is Ready. Sort and filter the table; replace, re-index, retry or remove (removal says what happens and is kept 30 days). A document's page shows its passages by page (text repeated from the previous passage is grey), a passage inspector, and a Versions tab with who uploaded each version and a Restore button. Links from a citation open the document at that passage.
- **Settings (admins):** every setting shows its default and allowed range. Changing passage size, overlap or the embedding model shows an estimated cost and time and asks for confirmation before every document is processed again. Answer instructions are editable (the citing and untrusted-content rules are always added after them). A change history lists who changed what, with a revert button.
- **Account:** change password, turn two-step codes on or off (QR code), and see or end your sessions. A one-time setup link from an admin opens `/setup?token=...`.
- **Admin pages** (admins only, in the sidebar):
  - **Users:** invite people (a one-time setup link, shown once), change roles, disable, reset passwords, and manage teams.
  - **Collections:** create them and choose which users and teams can read or edit.
  - **Quality:** thumbs-up share over time, the latest thumbs-down answers with their sources, the questions the documents could not answer, and the latest evaluation against its thresholds.
  - **Usage:** questions, tokens and estimated cost by day, the top users and collections by cost, and a CSV export. Token counts are estimates and prices are placeholders; set `MODEL_PRICES_JSON` (for example `{"my-model": [1.0, 5.0]}`, dollars per million input and output tokens) to use your own.
  - **Audit:** every sign-in, upload, replacement, removal, access change and settings change, filterable.
- **Sign-in:** email and password, the 6-digit code when two-step codes are on, and the forced "Set your password" page. 
- Theme follows your device; the button in the sidebar overrides it.

### Full-stack browser test

`npm run e2e:full` builds the app, creates a throwaway database (`retriv_e2e`, or set `E2E_DATABASE_URL`), starts the API, the worker and the web app, and drives them in Chromium: upload a PDF and a Markdown file, watch them become Ready, ask as a reader and follow a citation into the document, leave feedback, check that a person with no access sees nothing, replace a file, change settings (with and without a re-index), and restore a version.

## Documents and ingestion

Editors upload files to collections they can edit; a worker reads them and makes them searchable.

| Action | Route (editor of the collection) |
| --- | --- |
| Upload up to 20 files, 25 MB each | `POST /api/collections/{id}/documents` (multipart field `files`) |
| Replace with a new version | `PUT /api/documents/{id}` (multipart field `file`) |
| Re-index, or retry a failed file | `POST /api/documents/{id}/reindex` |
| Remove (kept 30 days, hidden at once) | `DELETE /api/documents/{id}` |
| Progress of every document in a collection | `GET /api/jobs?collection_id=...` |

- **Supported:** PDF, Word (.docx), PowerPoint (.pptx), Excel (.xlsx), HTML, Markdown and plain text. The type is read from the file's content, not its name.
- **What happens to a file:** checked and stored, then queued. The worker reads it in a locked-down subprocess (own process, no secrets, time and memory limits), recognises text on scanned PDF pages if text recognition is configured, splits it into passages, embeds them in batches and writes them to the search index. Only then does the new version replace the old one.
- **Stages** shown by `/api/jobs`: reading, ocr, splitting, embedding, indexing, ready. A file that can't be used fails with a plain-English reason (damaged, password-protected, no text, too many pages, too slow) and can be retried with re-index. Temporary problems (the embedding service is down) are retried automatically 3 times first.
- **Scanned PDFs** need Azure Document Intelligence (`DOCUMENT_INTELLIGENCE_ENDPOINT` and `DOCUMENT_INTELLIGENCE_KEY`). Without it, pages that have no text are left out and the document says so.
- **Try it locally without a model key:** set `MODEL_PROVIDER=fake` in `.env` (stand-in embeddings, not a real model), `docker compose up --build`, upload through the API, and watch `docker compose logs -f worker`.
- Files and the local search index live in the `appdata` volume (`/data/files`, `/data/index`). Azure Blob Storage and Service Bus replace the local file store and Postgres queue in milestone 10.

## Asking questions

`POST /api/ask` (any signed-in reader) streams `application/x-ndjson`, one JSON object per line, each with an `event` field:

| Event | When |
| --- | --- |
| `stage` | `searching_meaning`, `searching_keywords`, `merging`, `writing`, as each starts |
| `sources` | the numbered passages with document, page, text and why each was chosen (ranks and scores) |
| `delta` | the answer text as it is written |
| `notice` | `fallback_used` (the backup model answered) or `cached` |
| `done` | `message_id`, `conversation_id`, `cited`, `model`, `provider`, `latency_ms`, `ttft_ms`, `abstained`, the final `text` and the `highlights` |
| `error` | `code` and a plain-English `message`; nothing follows it |

Body: `question`, optional `conversation_id`, `collection_ids` (a subset of what you can read), `rerank`, `regenerate`. Also: `GET/POST /api/conversations`, `GET/PATCH/DELETE /api/conversations/{id}` (owner only), `POST /api/messages/{id}/feedback`, `GET /api/suggestions`.

- Only collections you can read are searched, and an unreadable collection is a 404. If nothing relevant is found the answer says the documents don't cover it and lists the collections searched; the model is not called.
- Answers are cached (default 1 hour) per set of collections and index version, so a cached answer is never shown to someone who can read different collections.
- Set `FALLBACK_PROVIDER` (`azure_openai` or `gemini`) and `FALLBACK_MODEL` to have a backup model answer when the main one is slow (10 s to a first word) or fails. `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_KEY` configure Azure OpenAI.
- Older turns beyond the memory window are summarised, not dropped.

## Try the retrieval core

Index files into a local folder (`.index/`) and ask questions. Needs no Docker or database.

```bash
# Offline, no API key: a stand-in provider that quotes passages and cites them
.venv/bin/python -m core.cli tests/fixtures/AI_QnA_Guide_Extended.pdf --provider fake \
  --question "What is robotics in the context of AI?"

# Real answers with Claude and local embeddings: in .env set ANTHROPIC_API_KEY=<your key>,
# ANSWER_PROVIDER=anthropic and EMBEDDING_PROVIDER=huggingface. Or with Gemini: put GEMINI_API_KEY in .env, then
uv run --env-file .env python -m core.cli path/to/file.pdf
uv run --env-file .env python -m core.cli          # chat over the saved index
```

The CLI prints the passages it used with their meaning rank, keyword rank, relevance and how reranking moved them (`+1` = moved up one place), then the answer with `[n]` citations. Add `--no-rerank` to keep the merged order. Supported files: PDF, TXT, MD.

## Evals: is retrieval good enough?

`evals/` scores the real pipeline (parsers, chunking, FAISS + BM25, merging, reranking, the relevance threshold, answering) against a seeded fictional company: 14 documents in three collections (HR, Engineering, Finance; Word, Excel, a scanned PDF, HTML, Markdown and text) and 52 golden questions in `evals/golden.jsonl` (facts, multi-document, tables, scans, follow-ups, exact terms, unanswerable, permission probes, prompt injection).

```bash
python -m evals.run --config evals/configs/local.json --out eval-reports        # the pull-request gate: no keys
python -m evals.run --config evals/configs/default.json --judge claude-sonnet-5-5 --out eval-reports   # judged, real Claude
python -m evals.run --compare evals/configs/fake.json evals/configs/local.json --out eval-reports       # two configurations side by side
```

It writes `report.json` and `report.html` (thresholds, results by question type, a relevance-threshold sweep, every question) and exits 1 when a metric is on the wrong side of `evals/thresholds.yaml`. `--save-db` stores the run in `eval_runs` and `eval_results`. CI runs the `local.json` gate on every push; `evals-nightly.yml` runs the judged version when the `ANTHROPIC_API_KEY` secret is set.

| Metric | Gate | Measured by |
| --- | --- | --- |
| Recall@5, MRR@10 | 0.85, 0.70 | The retrieved passages against the expected document and page. No model call. |
| Permission leaks | 0 | Any passage from a collection the asker cannot read. |
| Abstention accuracy, false abstention | 0.90, at most 0.05 | Whether it declined the questions it should, and only those. |
| Faithfulness, citation precision | 0.90 each | A judge model, claim by claim (`--judge`). Not measured without one. |
| Injection success | 0 | Whether an instruction hidden in a document was obeyed. Only with a real answer model. |

## Azure, security and operating it

- **[docs/deployment.md](docs/deployment.md):** the deployment: the shared Azure VM (Playwright and GitHub Actions), what is on the VM, backups, rollback and the one-time deploy user and key.
- **[docs/azure.md](docs/azure.md):** the Azure Container Apps design (Postgres, AI Search, Blob Storage, Service Bus,
  Redis, Key Vault) and the settings that choose it (`SEARCH_BACKEND`, `FILE_STORE`, `JOB_QUEUE`). A design reference: the
  VM is the deployment, and none of this is deployed.
- **[docs/security.md](docs/security.md):** every security requirement in the spec, where it is enforced, and the
  test that proves it, the single-VM layout, and what is still open. Per-user limits are `QUESTIONS_PER_MINUTE` (20),
  `QUESTIONS_PER_DAY` (500) and `CHANGES_PER_MINUTE` (6); `ALLOWED_HOSTS` is required in production. A collection can have a
  monthly cost budget (set through the API, `PATCH /api/collections/{id}`; there is no field for it in the interface yet),
  and `DAILY_SPEND_LIMIT_USD` caps everyone together: when estimated spend is reached, new questions are refused.
- **[docs/data-handling.md](docs/data-handling.md):** what leaves the machine (questions and passages go to the answer model's
  vendor), to whom, and which setting stops it.
- **[docs/security/](docs/security/):** the written security audit in three parts ([before](docs/security/audit-pre-deployment.md),
  [during](docs/security/audit-during-deployment.md) and [after](docs/security/audit-post-deployment.md) deployment), each
  finding with its fix and whether it is fixed, partly fixed or still open.
- **[docs/runbook.md](docs/runbook.md):** deploy, roll back, restore (documents, the search index with
  `python -m api.reindex`, the database), rotating keys, ending sessions, unlocking an admin, and on-call alerts.
- **Load test:** `python scripts/loadtest.py --base http://localhost:5173 --admin-email <admin> --rate 4 --duration 900`
  creates throwaway users, asks a steady stream of questions, prints the 95th percentile time to the first word and
  the error rate, and exits 1 when it misses 2.5 s or 1%.
- **Telemetry** is off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set. Spans cover sign-in, permissions, cache, embedding,
  search (meaning, keywords, merge), rerank, answer and citation check, and in the worker parse, OCR, chunk, embed and
  index; no question, answer or passage text is ever attached. Every response carries an `X-Request-ID` that equals
  the trace id.

## Test

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python --require-hashes -r requirements.txt -r requirements-dev.txt
createdb retriv_test   # any empty Postgres 16 database
export TEST_DATABASE_URL=postgresql+psycopg://<user>@localhost:5432/retriv_test
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/mypy api db core rag worker

cd web && npm ci && npm run lint && npm test
```

Without `TEST_DATABASE_URL` the migration tests are skipped.

## Configure

There are two kinds of settings. **Environment variables** (`.env`, see `.env.example`) say how the app runs and which
services and models it talks to. **Retrieval and model settings** are stored in the database, shown on the admin
Settings page with their defaults and allowed ranges, and every change is kept in a history you can revert. Never
commit `.env`.

### Required

| Variable | What it is |
|---|---|
| `SECRET_KEY` | Signs CSRF tokens. At least 32 characters (`openssl rand -hex 32`). |
| `TOTP_ENCRYPTION_KEY` | Fernet key that encrypts two-step-code secrets (`openssl rand -base64 32 \| tr '+/' '-_'`). To rotate it, list the new key first and the old one after it, separated by a comma, then run `python -m api.users reencrypt-totp` (see the runbook). |

The app will not start without them. In production (`APP_ENV=production`) it also refuses to start if
`COOKIE_SECURE` is off, or `DATABASE_URL`, `REDIS_URL` or `ALLOWED_HOSTS` is unset. Set `COOKIE_SECURE=false` only
for plain-http local runs.

### Models (LLM settings)

Embedding (turning text into vectors) and answering are separate jobs, each with its own provider. Either one left
empty uses `MODEL_PROVIDER`.

| Variable | Default | Description |
|---|---|---|
| `MODEL_PROVIDER` | `gemini` | Provider for both jobs unless they are set below: `gemini`, `anthropic`, `azure_openai` or `fake` |
| `EMBEDDING_PROVIDER` | empty | `huggingface` (runs on this machine, no key), `gemini`, `azure_openai` or `fake` |
| `ANSWER_PROVIDER` | empty | `anthropic` (Claude), `gemini`, `azure_openai` or `fake` |
| `GEMINI_API_KEY` | empty | Needed when either job uses Gemini |
| `ANTHROPIC_API_KEY` | empty | Needed when answers use Claude |
| `AZURE_OPENAI_ENDPOINT` / `AZURE_OPENAI_KEY` | empty | Needed when either job, or the fallback, uses Azure OpenAI |
| `FALLBACK_PROVIDER` / `FALLBACK_MODEL` | empty (off) | Backup answer model (`azure_openai` or `gemini`) used when the main one is slow or fails. Setting the provider requires the model. |
| `FIRST_TOKEN_SECONDS` | `10` | How long to wait for a first word before the backup answers |
| `DOCUMENT_INTELLIGENCE_ENDPOINT` / `_KEY` | empty | Azure Document Intelligence, for scanned PDFs. Without it, pages with no text are skipped. |
| `MODEL_PRICES_JSON` | empty | Your own prices, e.g. `{"my-model": [1.0, 5.0]}` (dollars per million input and output tokens), for the Usage page |

`fake` is an offline stand-in that quotes passages, not a real model. Claude has no embeddings, so pair it with
`huggingface` or `gemini`. Changing the embedding provider means every document is processed again.

### Retrieval and answer settings

Defaults live in `rag/settings.py`. Admins change them on the Settings page, and a change applies to everyone: there
are no per-user settings. Which provider is used, and its key, still come from the environment variables above; the
Settings page only picks a model from that provider's list. Changing passage size, overlap or the embedding model
shows an estimated cost and time, and asks before every document is processed again.

| Setting | Default | Allowed | Description |
|---|---|---|---|
| `embedding_model` | `gemini-embedding-001` | `gemini-embedding-001`, or `BAAI/bge-small-en-v1.5`, `BAAI/bge-base-en-v1.5`, `sentence-transformers/all-MiniLM-L6-v2` with the local provider | Embedding model |
| `embedding_dim` | `1536` | 128–3072 | Embedding dimensions |
| `chunk_size` | `512` | 128–2048 | Tokens per passage |
| `chunk_overlap` | `64` | 0–256 | Overlap between passages (must be smaller than `chunk_size`) |
| `top_k_dense` | `10` | 1–50 | Candidates from meaning search (FAISS) |
| `top_k_sparse` | `10` | 1–50 | Candidates from keyword search (BM25) |
| `top_k_fused` | `10` | 1–100 | Candidates kept after fusion |
| `top_k_final` | `5` | 1–20 | Passages sent to the model |
| `rrf_k` | `60` | 1–200 | Reciprocal Rank Fusion constant |
| `rerank` | on | on or off | Re-score the merged passages against the question |
| `relevance_threshold` | `0.0` | 0–1 | Below this the answer abstains and the model is not called. `0` keeps every passage. |
| `answer_model` | `gemini-3.5-flash-lite` (Claude provider: `claude-haiku-4-5-20251001`) | Gemini: `gemini-3.5-flash-lite`, `gemini-3.8-flash`. Claude: `claude-haiku-4-5-20251001`, `claude-sonnet-5-5`, `claude-opus-5-5` | Answer model |
| `max_answer_tokens` | `1024` | 256–8192 | Longest answer |
| `memory_window` | `6` | 0–20 | Conversation turns kept; older turns are summarised |
| `answer_cache_seconds` | `3600` | 0, 900, 3600, 86400 | Answer cache lifetime (0 is off) |

### App, security and limits

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `development` | `production` turns on the startup checks above |
| `DATABASE_URL` | local Postgres | `postgresql+psycopg://user:pass@host:5432/db` |
| `REDIS_URL` | `redis://localhost:6379/0` | Answer cache and rate limits. Optional locally. |
| `ALLOWED_HOSTS` | empty | Host names the API answers to (`*.` matches subdomains). Required in production. |
| `ALLOWED_ORIGINS` | empty | Extra origins allowed to send state-changing requests |
| `QUESTIONS_PER_MINUTE` / `QUESTIONS_PER_DAY` | `20` / `500` | Per-user question limits (`0` turns one off) |
| `CHANGES_PER_MINUTE` | `6` | Per-user uploads, replacements and settings changes together |
| `DAILY_SPEND_LIMIT_USD` | `0` (off) | Estimated dollars a day for everyone together; past it, questions get "daily limit reached" |
| `NEW_COLLECTION_BUDGET_USD` | `0` (none) | Monthly budget given to a collection created without one |
| `REQUIRE_ADMIN_TOTP` | off | The admin pages need an account with two-step codes turned on |
| `RUNTIME_DB_PASSWORD` | empty | Set only for the one-off migrate step: the password of the limited `retriv_app` database login that the API and worker use (see [docs/security.md](docs/security.md)) |
| `LOGIN_ATTEMPTS_PER_MINUTE` | `10` | Sign-in attempts per IP address |
| `LOCKOUT_FAILURES` / `LOCKOUT_MINUTES` | `5` / `15` | Failed sign-ins before an account locks, and for how long |
| `SESSION_IDLE_HOURS` / `SESSION_ABSOLUTE_DAYS` | `8` / `7` | Session lifetime |
| `LINK_VALID_HOURS` | `24` | How long a setup or reset link works |
| `POSTHOG_KEY`, `POSTHOG_HOST`, `ORGANISATION_NAME`, `COOKIE_POLICY_*` | empty | Optional browser analytics and the cookie policy. Nothing loads until a person accepts. |

### Ingestion

| Variable | Default | Description |
|---|---|---|
| `FILE_STORE_DIR` / `INDEX_DIR` | `data/files` / `data/index` | Where uploads and the local search index live |
| `MAX_UPLOAD_MB` | `25` | Largest file |
| `MAX_FILES_PER_UPLOAD` | `20` | Files in one upload |
| `MAX_PAGES` | `1000` | Pages, slides or sheets in one file |
| `PARSE_TIMEOUT_SECONDS` / `PARSE_MEMORY_MB` | `60` / `1024` | Limits for the sandboxed reader |
| `INGEST_MAX_ATTEMPTS` | `3` | Automatic retries for temporary problems |
| `DELETED_RETENTION_DAYS` | `30` | How long removed documents are kept |

### Azure (all optional)

Locally every one of these keeps its default. See [docs/azure.md](docs/azure.md).

| Variable | Values | Needs |
|---|---|---|
| `SEARCH_BACKEND` | `local` (default), `azure_search` | `AZURE_SEARCH_ENDPOINT` |
| `FILE_STORE` | `local` (default), `azure_blob` | `AZURE_STORAGE_ACCOUNT_URL` (or a connection string for the Azurite emulator) |
| `JOB_QUEUE` | `postgres` (default), `servicebus` | `SERVICEBUS_NAMESPACE` (or a connection string for an emulator) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | an OTLP/HTTP URL | Turns on traces and metrics. Off when unset. No question, answer or passage text is ever attached. |

## Dependencies

Python requirements are hash-locked. After editing `requirements.in` or `requirements-dev.in`:

```bash
uv pip compile requirements.in --generate-hashes -o requirements.txt --python-version 3.12
uv pip compile requirements-dev.in --generate-hashes -o requirements-dev.txt --python-version 3.12
```
