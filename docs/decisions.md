# Decisions

Choices made where the spec was ambiguous. Newest last.

- **M1: models use portable SQLAlchemy types** (`Uuid`, `JSON`) so the same models work on Postgres and in unit tests. Postgres is still the only supported database.
- **M1: `audit_log` is insert-only at the database level** with a trigger that rejects UPDATE and DELETE, not just by convention.
- **M1: IDs are UUIDs** for every table except `sessions` (SHA-256 hex of the cookie value) and `password_resets` (token hash).
- **M1: web scaffold is deliberately tiny** (React 19 + Vite + TypeScript) so the Compose `web` service and CI have something to build; the real UI starts in milestone 6.
- **M1: pip-audit runs in CI only**; it needs network and isn't part of the local test run.
- **M1: Trivy ignores unfixed vulnerabilities.** The python:3.12-slim base image has HIGH findings in Debian packages with no patch yet. The image runs `apt-get upgrade` to take every available patch, and the scan fails only on findings that have a fix. Python packages had none.
- **M1: gitleaks runs as a binary over the full history**, not through gitleaks-action, whose `first-commit^..HEAD` range cannot resolve for a root commit.
- **M1: repo uses SHA-1 object format.** It was first created as SHA-256, which `actions/checkout` cannot fetch, so history was replayed into a SHA-1 repo.

## Milestone 2: retrieval core

- **Tokens are counted with a simple tokenizer** (words and punctuation marks), not a model's own tokenizer. Close enough to size passages, needs no network or extra dependency, and gives the same count everywhere. Swap `core/chunking.count_tokens` if an exact count ever matters.
- **Headings:** Markdown `#` lines and short numbered lines such as `2. AI in Practice` start a section. The heading line stays in the passage text so its words are searchable, and the path (`1. Overview > ...`) is stored separately. Headings stay open across page breaks.
- **Passages under 10 tokens are dropped**, as in the prototype.
- **Overlap is sentence-aligned:** the next passage starts with the last whole sentences of the previous one that fit in the overlap, or the last N tokens when one sentence alone is longer. A sentence longer than the chunk size is cut by tokens.
- **Each page is chunked on its own,** as in the prototype. A question at the foot of one page and its answer at the top of the next end up in different passages. Both are usually retrieved together, but merging across page breaks is a possible later improvement.
- **Keyword search differs from the prototype in two small ways.** Words are lower-cased alphanumeric runs (the prototype split on whitespace, so "RAG." and "rag" differed), and only passages sharing at least one word with the query are candidates (the prototype also returned zero-score passages, which only added noise to the merge).
- **BM25 is built from the allowed collections only,** per set of collections and cached per index version. Scores therefore cannot be influenced by passages the user may not see. Dense search uses a FAISS id selector so only allowed rows are scored.
- **Indexes are `chunks.json` plus `vectors.npy`** (loaded with `allow_pickle=False`). The FAISS and BM25 structures are rebuilt in memory on load. No pickle.
- **"Rerank" is cosine similarity against the stored passage vectors,** as in the prototype (no cross-encoder), but with no embedding call per candidate. It uses the same embeddings as the meaning search, so it mainly re-sorts the merged list by meaning. Rerank off keeps the merged order; the cosine score still decides the threshold.
- **Relevance threshold defaults to 0** (keep everything; abstain only when nothing is found) until the evals in milestone 8 can set a real value.
- **Chunk ids are UUIDv5** of document id and passage number, so re-indexing the same document gives the same ids.
- **`core/pipeline.py` and `core/providers/fake.py` were added** beyond the layout in the spec. The pipeline ties search, rerank and answering together for the CLI now and the Ask API later. The offline provider is a deterministic stand-in (hashed-word embeddings, quotes passages) so tests and demos need no key; it is not a model.
- **Deferred to milestone 5 (Ask API):** evidence highlighting in passages, summarising older conversation turns, the answer cache, the Azure OpenAI provider and failover. Conversation history is passed in by the caller and cut to the memory window.

## Milestone 3: auth and permissions

- **Two columns added to `users`** (migration 0002): `totp_enabled`, so a half-finished setup does not turn two-step codes on, and `totp_last_step`, so a code cannot be used twice.
- **Two secrets are required in every environment:** `SECRET_KEY` (signs CSRF tokens) and `TOTP_ENCRYPTION_KEY` (encrypts TOTP secrets at rest). The app refuses to start without them, so Compose now reads `.env` (created from `.env.example` plus two generated values) instead of `.env.example`.
- **Password check is rules plus a bundled list of common passwords,** not a lookup against a breached-password service (that would send data off the machine). The rules: 12 or more characters; not a common word with digits or symbols added; no keyboard runs or near-single-character strings; no part of the name or email longer than 3 characters. A breached-password lookup can be added later.
- **Two-step sign-in:** if the password is right and codes are on, the first request answers `needs_code` (no session). The second request repeats email, password and the code. A wrong code counts as a failed sign-in and feeds the lockout. This tells someone who already knows the password that codes are on, which is normal for two-step flows.
- **Lockout:** 5 failures lock the account for 15 minutes; while locked, even the right password gets the same generic error. The count resets on success and when the lock runs out.
- **Rate limits:** 10 attempts a minute per IP on sign-in and on set-password. Redis in production, in memory in tests. If Redis is down the limiter lets requests through (the lockout still applies). The client IP is the socket address; `X-Forwarded-For` is not trusted until the proxy setup is known (milestone 10).
- **CSRF:** the token is an HMAC of the session id, sent in `X-CSRF-Token`; sign-in and `GET /api/me` return it. A separate check rejects state-changing browser requests whose `Origin` is not the site itself (or listed in `ALLOWED_ORIGINS`) or whose `Sec-Fetch-Site` is cross-site or same-site, sign-in included. Requests with no `Origin` (scripts) are allowed but still need the token. Security headers, the host allowlist and the other per-user rate limits are milestone 11.
- **Sessions end on:** logout, password change, password reset, role change and disable. After a password change the current device gets a fresh session; every other session ends. The cookie is a session cookie (no fixed lifetime); the idle and absolute limits are enforced on the server.
- **Admin password reset** also sets "must change password", so the old password stops being enough at the next sign-in.
- **Additions to the API in the spec:** `POST /auth/set-password` (finish a setup or reset link), `GET /collections/{id}/access`, and `DELETE /auth/totp` asks for the password. `POST /auth/totp/setup` returns the secret and an `otpauth://` link; the UI draws the QR code.
- **Setup and reset links** are stored only as SHA-256 hashes. A new link for a user cancels their older unused ones. A weak password does not use up the link.
- **Edit access needs an edit grant and the editor role.** A reader with an edit grant can still only read. Admins read and edit everything. Disabled users get nothing.
- **There must always be one active admin:** demoting or disabling the last one is refused.
- **`GET /status` counts only readable collections.** Model names come from the default settings until settings are stored (milestone 7).
- **Document routes are read-only for now** (list and details). Upload, replace, re-index and remove arrive in milestone 4. The leak tests for conversations, feedback and cached answers are added with those features in milestone 5.
- **Argon2id parameters:** 64 MiB, 3 passes, 2 lanes by default. Tests use a small setting through environment variables so hashing stays fast.
