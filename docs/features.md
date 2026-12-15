# How Retriv was built, feature by feature

Retriv did not start from nothing. Its search core comes from Parth's prototype, a command-line
hybrid-retrieval tool. The look and feel and the security habits come from earlier reference
work. Everything else was added for Retriv. This page lists each feature and where it came from.

Status: **Done** means it is built and tested. **Planned** means it is in the build spec but not
built yet.

## From Parth's prototype (the search core)

| Feature | What it does | Where it lives |
|---|---|---|
| Dense (meaning) search | Finds passages whose meaning is close to the question, using a FAISS index of embeddings | `rag/search/` |
| Keyword search (BM25) | Finds passages that share the exact words of the question | `rag/search/` |
| Reciprocal Rank Fusion | Merges the meaning and keyword result lists into one ranking | `rag/search/fusion.py` |
| Re-ranking | Re-scores the merged top passages against the question | `rag/rerank.py` |
| Answer step | Builds a prompt from the best passages and asks the model for an answer | `rag/answer.py` |
| Default retrieval settings | Passage size 512 with 64 overlap, how many passages each step keeps, RRF constant 60 | `rag/settings.py` |
| Compare mode idea | Run the same question under different settings and compare | reused by the evals harness |

## From earlier reference projects (by feature, not by repo)

| Feature | What it does |
|---|---|
| Interface language and design tokens | Page layout, spacing, type scale, light and dark themes (the colours are now our own violet) |
| Ask page | Question box, streamed answer, citation chips, Sources panel with "why this passage" |
| Sidebar status block | Shows whether the index is ready, how many passages and documents, and the model in use |
| Settings sections | Grouped retrieval, model and answer settings with plain-English labels |
| Document explainer | The "How a document becomes searchable" panel |
| Evidence highlighting | Marks the words in a passage that support the answer |
| Fixed citation and untrusted-text rules | Passages are fenced in the prompt and the model is told to treat them as data, never instructions |
| Safe file reading | Uploaded files are parsed in a separate locked-down process, with size and page limits |
| Audit trail | Security-relevant actions are written to a log |
| Model fall-back | If the main model is slow to start answering, the request moves to a backup model |
| Re-ranking from stored vectors | Re-scoring uses the saved embeddings, so no extra embedding calls |
| Citation highlighting | Citation numbers in the answer link to the exact passage |
| Pre-deploy checks and rollback | Scripted checks before a release and a way to undo one (reused in the Azure milestone) |
| Telemetry setup | OpenTelemetry tracing hooks (reused in the Azure milestone) |

## New in Retriv

### Accounts and permissions
- Sign-in managed by the app: Argon2id password hashing, sessions, optional authenticator-app
  two-step login, CSRF protection, rate limiting. **Done**
- Roles (reader, editor, admin), teams, and per-collection read and edit grants. **Done**
- One permission filter used by every query, so a hidden document looks exactly like one that
  does not exist. A leak test suite proves it. **Done**
- Admin pages: Users and teams, Collections, Quality, Usage with CSV export, and Audit. **Done**

### Collections and documents

A **collection** is the unit of access; a **document** is a file that lives in exactly one collection. Access is
granted per collection (to users and teams, read or edit), never per file, so "who can see this?" has one answer and
it is easy to audit. That one boundary also scopes everything else: a question searches only the collections the
person can read, the answer cache is keyed by that set, usage and cost are split by collection, and a collection can
carry a monthly cost budget. A collection the person cannot read looks exactly like one that does not exist (404).
The two pages follow the split: **Collections** (admins) creates them and sets who may read or edit; **Documents**
(editors) adds, replaces and removes files inside a collection they can edit.

### Documents
- Upload API and Documents page: drag and drop, progress, duplicate detection, status filters,
  sorting. **Done**
- Many file types: PDF, Word, PowerPoint, Excel, HTML, Markdown, text. **Done**
- Scanned pages read with text recognition (Azure Document Intelligence). **Done**, not yet tried
  against the real service
- Background worker and job queue in Postgres, with retries and progress stages. **Done**
- Versioning: replacing a file keeps the old version until the new one is searchable, so answers
  never go missing. Soft delete with 30 days to restore. **Done**
- Document detail page with version history. **Done**

### Asking
- Streamed answers over a line-by-line JSON stream with stage updates. **Done**
- Conversations with follow-up questions, and a short summary of old turns to keep context small.
  **Done**
- Thumbs up or down feedback on answers. **Done**
- Abstention: when no passage is relevant enough, the app says it cannot answer instead of
  guessing. **Done**
- Citation check: answers that cite a passage that was not retrieved are flagged. **Done**
- Answer cache that is safe across users, because the key includes what the user may read.
  **Done**
- Switchable model providers (Gemini, Azure OpenAI, a fake one for tests). **Done**
- Claude for answers and local Hugging Face embeddings, chosen by separate environment variables
  for embedding and answering. The embedding model is baked into the Docker image for Azure. **Done**

### Settings
- Settings stored in the database with full history, so any change can be reviewed. **Done**
- Cost and time estimate before a change that needs re-indexing, then a guided re-index. **Done**
- Rebuilding an empty index safely when the embedding size changes. **Done**

### Running it
- Docker Compose stack: API, worker, web (nginx), Postgres, Redis. **Done**
- Seed script for a first user and documents. **Done**
- CI: lint, tests, browser tests in light, dark and phone sizes, accessibility checks, a full-stack
  journey test, secret scanning and image checks. **Done**
- Page-size and colour-contrast checks as unit tests. **Done**
- Violet theme with accessible contrast. **Done**

### Quality and release
- Usage events with an estimated token count and cost for every answer, question embedding and
  document embedding, shown by day, user and collection. **Done**
- Evaluation harness: seeded test company, 52 golden questions, recall, ranking, declining,
  permission-leak and (with a judge model) faithfulness scores, a relevance-threshold sweep, an
  HTML report, side-by-side compare, and a CI gate. **Done**, including the Quality page that shows the
  results
- Azure: the deployment is the VM stack (Docker Compose on a shared Azure VM, images built and scanned in CI, rollback).
  An AI Search backend, Blob storage, Service Bus wake-ups, Key Vault references, OpenTelemetry spans and metrics and
  Bicep templates also exist, tested against stand-ins, and are kept as a design reference that will not be deployed.
  **Done as the VM deployment**
- Hardening: security headers, host allowlist, per-user rate limits that stay on when Redis is down, spend ceilings (per
  collection, per day, a default for new collections), an app database login that cannot rewrite the audit log, base
  images and the embedding model pinned by digest and checksum, a weekly vulnerability scan, an automated security
  suite, a load-test tool, an index-rebuild command, break-glass commands (unlock, end all sessions, key rotation, audit
  export) and a runbook. **Done**, apart from the accessibility audit and the budget field on the Collections page; the
  load test has not run against real models. What is left open is listed in `docs/security.md`.
