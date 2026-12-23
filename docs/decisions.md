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

- **Tokens are counted with a simple tokenizer** (words and punctuation marks), not a model's own tokenizer. Close enough to size passages, needs no network or extra dependency, and gives the same count everywhere. Swap `rag/chunking.count_tokens` if an exact count ever matters.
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
- **`rag/pipeline.py` and `rag/providers/fake.py` were added** beyond the layout in the spec. The pipeline ties search, rerank and answering together for the CLI now and the Ask API later. The offline provider is a deterministic stand-in (hashed-word embeddings, quotes passages) so tests and demos need no key; it is not a model.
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

## Milestone 4: ingestion

- **Local file store and Postgres queue only, for now.** `FileStore` has a folder-based implementation and `JobQueue` a Postgres one (`SELECT ... FOR UPDATE SKIP LOCKED`). Azure Blob Storage and Service Bus belong to milestone 10, as listed there; the interfaces are what they will plug into. The Compose `azurite` service stays unused until then. `api` and `worker` share one `appdata` volume for files and the local index.
- **The page limit is checked by the sandboxed reader, not at upload.** Counting pages in the API process would mean parsing an untrusted file outside the sandbox. Type, size and archive-size checks happen at upload; a file over the limit (1,000 pages, slides or sheets, `MAX_PAGES`) is accepted, then fails with "This file has N pages; the limit is M."
- **What the sandbox enforces.** Every reader runs in a separate Python process with an empty environment (no database URL, no keys), a wall-clock timeout (60 s) and a CPU-time limit everywhere. The memory ceiling (1 GB) is applied on Linux only, because macOS does not enforce address-space limits. The no-network rule blocks sockets inside the process; that stops accidents and simple abuse but not native code, so real isolation (no network for the container, read-only file system) is a milestone 10 and 11 job.
- **Type detection reads the bytes.** PDF by its header; Office files by what is inside the zip (and a zip whose contents unpack to more than 500 MB, or have over 10,000 entries, is refused); anything else must look like text. The extension only chooses between HTML, Markdown and plain text. Old `.doc`, `.xls` and `.ppt` files get a message asking for a re-save. Text files are read as UTF-8 and bad bytes are replaced.
- **Uploads answer per file.** A request returns one result per file (`queued`, `skipped` or `rejected`, with a reason), so one bad file does not lose the others. Only a request with too many files is refused as a whole. File names are cleaned for display and never used as paths; files are stored under `documents/<document id>/<version id>`.
- **Duplicates.** The same bytes as a document already in the collection (its current version, or its only version while still processing) are skipped. A different file with a name already in the collection is rejected with a pointer to Replace. Failed documents do not count, so a fixed file can be uploaded again.
- **Replace and re-index make a new version.** The current version keeps answering until the new one is fully indexed; then the current version switches, the old version's passage rows and index entries are removed, and its file and version row stay as history. A re-index of a ready document is a new version of the same file (same checksum); a re-index of a document whose newest version failed runs that version again. This is also the "Retry" for failed files. Replace and re-index return 409 while the document is queued or processing, so two changes can never overtake each other.
- **A failed replacement is not a failed document.** The old version stays current and searchable, the status stays `ready`, and `error` carries "The new version couldn't be processed. ...". `error` on a ready document is also used for "N pages had no readable text and were left out". The UI should show it as a note.
- **Passage ids come from the version, not the document,** so the old and new version can sit in the index together while the switch happens. For those moments both are searchable. Milestone 5 should drop hits whose `version_id` is not the document's current version, and hits for removed documents.
- **Retry policy.** A problem with the file itself (damaged, password-protected, no text, too many pages, too slow) fails at once, because trying again cannot help. Anything else (embedding service, text recognition, unexpected errors) is retried: each embedding batch up to 3 times (1 s, 2 s), and the whole job up to 3 attempts, waiting 30 s and then 2 minutes. A worker that dies mid-job loses its 15-minute lease and the job is handed out again; a job handed out more than 3 times is failed.
- **Unexpected errors log only their type,** never their message, because parser errors can quote file content. The reader and the user see a fixed plain-English message.
- **Text recognition for scanned PDFs** calls Azure Document Intelligence's read model over REST (`DOCUMENT_INTELLIGENCE_ENDPOINT` and `_KEY`). It has only been exercised against a simulated service in tests, not the real one. Only pages with no text layer are sent. Without it configured, pages with no text are left out with a note, and a PDF with no text at all fails with "text recognition isn't set up". Images inside Word and PowerPoint files are not recognised.
- **Table rows and list items become `- ` lines** (Word and PowerPoint tables, Excel rows, HTML lists), because the chunker splits on those. Headings become `#` lines. Excel files make one page per sheet, with the sheet name as a heading; PowerPoint one per slide, with speaker notes. Word and HTML have no pages.
- **Removing a document only marks it** (`deleted_at`). The API hides it at once, in lists, details, counts and jobs. The worker then drops its passages from the index and the passage rows (every idle cycle) and, after 30 days, deletes its files and rows (checked hourly).
- **`GET /jobs` needs `collection_id`** and returns the latest job of each document in that collection. Job states are `queued`, `processing`, `done`, `failed`; stages are `reading`, `ocr`, `splitting`, `embedding`, `indexing`, `ready`.
- **Deferred.** "Passages by page" in `GET /documents/{id}` and the restore action wait for milestone 7 (the API has no search index handle yet). Per-user rate limits on uploads are milestone 11.
- **The worker keeps the local index in memory and saves it after each document.** One worker process only. If it dies between the database switch and the save, the previous version's passages can linger in the saved index until the next re-index. Azure AI Search (milestone 10) removes this.

## Milestone 5: Ask API

- **Extra fields on events.** `done` also carries `conversation_id` (a new chat has no id until the first answer), `text` (the answer after invalid citations were removed, so the client can replace what it streamed) and `highlights` (`{"1": "sentence", ...}`). The supporting sentence depends on the finished answer, so `sources` always has `highlight: null` and the highlights arrive in `done`, and are stored with the sources.
- **Highlighting** (`rag/evidence.py`) matches the answer sentences that cite `[n]` against the sentences of passage `n` by shared content words. It needs at least 3 shared words and at least half of the shorter sentence's words, otherwise it highlights nothing. It is a word-overlap heuristic, not a model, so a heavily paraphrased answer gets no highlight.
- **The API reads the worker's index.** `LocalFileIndex` reloads `chunks.json` when its modification time changes; searches run under a lock because the local backend builds caches lazily. Hits for removed documents and for versions that are not the document's current one are dropped after the search (this is the milestone 4 note). A hit list can therefore be shorter than the settings say for a moment during a replacement.
- **Cache key** is a hash of the normalised question, the sorted set of collections searched, the index version (the file's modification time) and a fingerprint of the settings and system prompt. It does not include the user, so people who can read the same collections share answers, and nobody gets an answer built from a collection they cannot read. Only first questions of a conversation are cached, because a follow-up depends on the earlier turns. Abstentions and fallback answers are not cached. A cached answer is used only if every document it cites is still live and current. If Redis is down the cache is skipped. The lifetime is a setting (off, 15 minutes, 1 hour, 1 day); the stored settings page is milestone 7.
- **Fallback** is a per-request `FailoverProvider`: the secondary answers if the primary has not produced a word in `FIRST_TOKEN_SECONDS` (10), fails, or ends empty. After the first word the primary is committed, and a later failure is an `error` event, so nobody gets two answers stitched together. Embeddings always come from the primary, because the index was built with it. Turn it on with `FALLBACK_PROVIDER` (`azure_openai` or `gemini`) and `FALLBACK_MODEL`. A timed-out primary's thread is left to finish by itself; Python cannot cancel it.
- **Azure OpenAI** is a small REST client (no extra dependency) for streamed chat and embeddings, with the deployment name as the model. It has only been run against a simulated service in tests, not a real deployment, so check the API version (`2024-10-21`) and parameter names against yours before relying on it.
- **Older turns are summarised** with the answer model into `conversations.summary`, folded forward one turn at a time as turns leave the memory window (migration 0004). That is one extra short model call per question once a chat is longer than the window. The summary goes into the history fence in the prompt, so it is treated as untrusted like the rest. If summarising fails the answer carries on with the previous summary.
- **Starter questions** come from section headings of readable documents ("What does the section “X” say?"), with no model call. Documents with no headings give none.
- **Collections you cannot read** in `collection_ids` give the same 404 as ones that do not exist, rather than being dropped silently. A user who can read nothing gets the abstention message ("Collections searched: none") and the model is never called.
- **Conversations belong to their owner only,** admins included. Sources shown for an old answer carry passage text only while the user can still read the collection and the document is live; otherwise `available` is false and the text, name and highlight are withheld.
- **Regenerate** is `regenerate: true` on `/ask`: the last answer and its question are removed and the question is asked again.
- **Feedback** keeps one row per user and message; sending it again replaces it, and a reason is kept only with a thumbs down.
- **What is saved when things go wrong.** The question is saved before answering, so it stays in the conversation if the answer fails; no assistant message is saved on an error or when the client disconnects.
- **Not done here:** usage and cost events (milestone 9), the per-user question rate limit and daily cap (milestone 11), stored settings and the admin-edited system prompt (milestone 7), and traces and metrics (milestone 10). The request's database session stays open while the answer streams; revisit under load in milestone 11.

## Milestone 6: UI part 1

- **The browser tests simulate the API.** The Playwright flows (asking, citations, source selection, feedback, conversations, sign-in, both themes, a 390 px phone) run against the built app with `page.route` answering every `/api` call (`web/e2e/mock.ts`). That tests what the screen does, quickly and without a database or a model. The first full-stack flow, upload to answer in a real browser, is the milestone 7 acceptance test. The mock follows the real API's shapes, and a backend change to an event or field needs the mock changed too.
- **Sign-in pages come now, the Account page later.** Nothing else in the UI works without signing in, so this milestone has the login card (with the second step for two-step codes) and the forced "Set your password" page. The Account page (two-step setup, active sessions) is not in any milestone's list; it should go with milestone 7. Setup and reset links (`/auth/set-password`) have no page yet either.
- **Pages from later milestones are placeholders.** Documents, Settings and the admin pages are in the navigation (admins see the admin group) and open a page that says "This page isn't available yet." The Documents count in the sidebar is real.
- **One colour differs from the original design.** `--ink-3` is `#636b64`, not `#687069`, because the original reaches only 4.4:1 on the question-bubble colour and the spec asks for 4.5:1 on every pair. A unit test reads `styles.css` and checks every text-on-surface pair in the light theme, the manual dark theme and the system dark theme. The dark palette is new, with the same token names plus `--on-acc` for text on accent buttons.
- **Theme:** follows the device; a button in the sidebar overrides it and remembers the choice in `localStorage`. A reload keeps it.
- **Page numbers in the Sources panel read "Page 4", not "Page 4 of 12"** because the sources payload does not carry the document's page count. Adding it means a lookup per answer; left for when the document page exists (milestone 7).
- **Extra event field.** Every event except `delta` and `notice` now carries `conversation_id`, so a new chat keeps its address even if the answer fails before `done`. "Try again" and "Regenerate" both send `regenerate: true` with the same question, so the server replaces the dangling or old pair instead of adding a duplicate. The conversation sources also return `chunk_id`, for the "Open page in the document" link (`/documents/<id>?page=4&passage=<chunk>`, which the document page in milestone 7 will answer).
- **Stopping an answer** keeps the words already on screen, marked "Stopped.", but nothing is saved on the server (as decided in milestone 5), so they are gone after a reload; the question stays in the conversation.
- **A question sent as the session ends** is put back in the composer after sign-in. The composer's unsent text is kept in `sessionStorage` per tab and is never sent anywhere; it is not part of logs or analytics.
- **Markdown is rendered with raw HTML skipped, images dropped and every link shown as plain text**, so an answer cannot put an image, script or outside link on screen. Only `[n]` markers become buttons.
- **Screen readers:** the streaming answer has `aria-busy`; a separate polite live region announces the finished answer once.
- **Layout:** at 1,024 px and wider, the sidebar is 240 px, the Sources panel 380 px, and the conversation list a collapsible 260 px column. Below that the sidebar and the conversation list are drawers and Sources is a bottom sheet; the feedback popover anchors to the whole answer footer because anchoring it to the buttons pushed it off a phone screen (the browser test caught this).
- **Conversation search is done in the browser** on the loaded list (the newest 200), not by the server.
- **Size:** the first load is 74 KB gzipped; the Ask page and the Markdown renderer (58 KB) load when needed. `npm run size` fails above 250 KB and runs in CI.
- **Not done here:** PostHog (milestone 10), ESLint (the `lint` script is the TypeScript check, as before), and any cross-browser run (Chromium only).
- **Serving:** the web container now proxies `/api` to the API with buffering off (`web/nginx.conf`), so the cookie and CSRF checks see one origin and answers stream. I could not run Docker here, so the container build and the proxy are untested.

## Milestone 7: UI part 2

- **Settings are stored in `settings_history`; the newest row is current.** Every save adds a row, so history and revert are the same data; revert stores the old values as a new row, and nothing is erased. The API reads the newest row at most 5 seconds late, and the worker re-reads it for every job. Admin-editable answer instructions are stored with the rest, are limited to 4,000 characters, and are never written to the audit log (it records which fields changed, not their text).
- **Allowed values come from the model definitions** (`rag/settings.py`), so the screen's ranges and the server's checks cannot drift apart. The answer and embedding model lists are fixed per provider (Gemini only for now); other providers accept any name until their lists are decided.
- **Re-index changes.** Changing passage size, overlap, embedding model or embedding size returns 409 `reindex_required` with an estimate until the caller confirms; confirming queues every ready document again as a new version of its file. Documents already queued or processing are left alone, because they will be processed with the new settings anyway. The estimate assumes $0.15 per million tokens and 100,000 tokens a minute (`EMBEDDING_USD_PER_MILLION_TOKENS`, `REINDEX_TOKENS_PER_MINUTE`); these are placeholders, not your provider's real price.
- **A new embedding size starts an empty index.** Old vectors cannot be searched with new ones, so the worker begins a fresh index at its next job. Until documents refill it, questions answer "The search index is being rebuilt after a settings change" (`index_rebuilding`) rather than returning wrong results. Changing the embedding model without changing the size is treated the same way for the re-index, but keeps the index.
- **Document page data.** `GET /documents/{id}` returns the current version's passages in reading order, read from the search index by the ids kept in Postgres. Repeated text is found in two ways: the characters at the start of a passage that repeat the end of the previous one (20 or more), and a running header shared by the first passage of at least half the pages (and at least three). Both are heuristics on the passage text; the chunker joins lines, so a header is only found when it leads the first passage of its page.
- **Restore** makes an earlier version a new version of that file (it does not undo the replacement): the file is stored under its own key, processed again, and the current version keeps answering until it is ready. It is refused for the version already in use, while the document is being processed, and when the old file has been purged.
- **Account page and setup link.** Change password, two-step setup (the QR code is drawn in the browser from the `otpauth://` link, so the secret never goes to a third party), turning it off with the password, and ending other sessions. The `/setup?token=` page finishes an admin's one-time link.
- **Pages are loaded on demand** (Documents, document page, Settings and Account each their own file; the QR library loads only when two-step setup starts). The first load is still about 75 KB gzipped.
- **A wide table no longer makes a phone zoom out.** Chrome on a phone widened its layout to fit a wide table even inside a scrolling box; paint containment on the table wrapper stops that. The browser tests check for sideways overflow on the new pages.
- **The full-stack test** (`npm run e2e:full`) runs one story against the real API, worker, Postgres and web app, with the offline stand-in model. It runs in CI as its own job. It uses `APP_ENV=test`, which swaps Redis for in-memory limits and caching, and raises the login limit so one test run can sign in many times from one address. The Gemini and Azure paths are still untested against the real services.
- **Docker Compose now works end to end** (checked here with Colima): the API reports healthy only after its migrations, the worker waits for that, and the web container proxies `/api` with Docker's DNS re-asked every few seconds (nginx otherwise kept the API's old address after a restart and answered 502). `api.dev_seed` takes `--password-stdin` for scripts.
- **`.env` no longer affects tests** (they ignore it), so a developer's local settings cannot change results.
- **Not done:** the admin pages (Users, Collections, Quality, Usage, Audit) are milestone 9, so users, teams, collections and access still need API calls; there is no page for a person to request access; and "Open page in the document" opens the document page at the passage, not a rendered copy of the original file.

## Theme: violet instead of green

- **The accent is violet, taken from the portfolio palette** (`#6d28d9` in light, `#a78bfa` in dark, with tints `#ece6f7` and `#2a1b45`), and the neutrals lean slightly violet, so Retriv no longer looks like the original green. Layout, type, radii and spacing are unchanged. The contrast test (every text and surface pair at 4.5:1 or better, in light, dark and system-dark) passes with the new colours.

## Claude for answers, local Hugging Face embeddings

- **Two providers, two jobs.** `EMBEDDING_PROVIDER` and `ANSWER_PROVIDER` are separate and each falls back to `MODEL_PROVIDER`, so existing setups keep working. Claude has no embeddings API, so it can only answer; the Hugging Face provider can only embed. Using either for the other job raises a plain error that names the variable to change.
- **Claude is called over REST** (`/v1/messages`, streamed), like Azure OpenAI, so there is no new SDK to pin. A rejected key gives "Anthropic rejected the API key" and never echoes the key. Models offered: `claude-haiku-4-5-20251001` (the default), `claude-sonnet-5-5`, `claude-opus-5-5`.
- **Local embeddings use fastembed (ONNX)** with `BAAI/bge-small-en-v1.5` (384 numbers per passage) by default; `bge-base-en-v1.5` (768) and `all-MiniLM-L6-v2` (384) are also allowed. The vector size is fixed by the model, so Settings rejects a different size. Bge's optional "query instruction" prefix is not used.
- **Deployable on Azure without a download at run time.** The Docker image fetches the model at build time (`--build-arg EMBED_MODEL=` picks another) and runs with `HF_HUB_OFFLINE=1`. A model that isn't in the image fails with a message saying to rebuild. This adds a few hundred MB to the image.
- **Switching providers.** A saved answer model that belongs to another vendor is replaced at answer time by the new provider's first model, so switching `ANSWER_PROVIDER` needs no other step. Switching `EMBEDDING_PROVIDER` changes the vectors, so choose the new embedding model in Settings and confirm the re-index. A fresh install with no saved settings starts with the models that fit the chosen providers.
- **The sidebar shows the embedding and answer models actually in use.**
- **Not verified against the real service:** the Claude path is tested with a mocked HTTP server only, because no Anthropic key is available to the build. The local embeddings were run for real (a matching sentence scored 0.80 against 0.43 for an unrelated one).

## Milestone 8: evals harness and the quality gate

- **The gate uses real local embeddings and the stand-in answerer** (`configs/local.json`): bge-small runs offline and deterministically with no key, so every push measures real retrieval. The hashing stand-in embedder (`configs/fake.json`) is kept for the harness's own tests only. It cannot tell an answerable question from an unanswerable one, so abstention is not gated on it, and the cosine rerank hurts it (recall 0.78 with the rerank, 0.90 without).
- **Measured results (bge-small, 52 questions):** recall@5 1.00, MRR@10 0.99, no permission leaks. This is the first real evidence for the relevance threshold, which was provisionally 0: **0.64** gives abstention accuracy 0.92 and false abstention 0.05; 0.63 gives 0.83 and 0.025; 0.65 gives 0.92 and 0.075. A fresh install that uses bge-small now starts at 0.64. Other embedding models score on other scales and need their own sweep (`report.html` shows it).
- **The margin is thin and the set is small.** Only 12 questions should be declined and 40 should be answered, so one question moves false abstention by 2.5 points and 0.64 sits exactly on the limit. Treat 0.64 as a good starting point, not a proven optimum; add golden questions when real ones fail.
- **Judged metrics are not run in CI on every push.** `--judge heuristic` (word overlap) is a free stand-in that the harness tests use; `--judge <model>` asks a model with the versioned prompts in `evals/judges/`. A broken judge reply is recorded on the question, not fatal. Faithfulness, citation precision and correctness have not been run against a real model yet, because no Anthropic key was available to the build.
- **Injection success is only reported with a real answer model**, because the stand-in just quotes passages and so cannot obey or ignore an instruction.
- **Sabotage tests show the gate can fail:** a backend that ignores the collection filter, search that finds nothing, a model that always answers, and a model that obeys a hidden instruction each fail their gate (`tests/evals/test_harness.py`).
- **Not done:** the Quality page that reads `eval_runs` is milestone 9; the load test and the nightly workflow have not run in GitHub yet.

## Milestone 9: admin pages, usage and cost

- **Usage is recorded at the source.** An answer writes a `usage_events` row in the same commit as its message, plus one for embedding the question; the worker writes one per document version. Cached answers and abstentions record no answer event (no model was paid for). Providers report no token counts, so tokens are **estimated** with the app's own tokenizer; prices in `core/pricing.py` are **placeholders** (override with `MODEL_PRICES_JSON`). Cost is therefore indicative, not a bill.
- **A day is a UTC day.** Every chart covers the last N days including today, with zero-filled days. The window uses the app clock.
- **Collections share an event's cost evenly.** An event that searched several collections splits its cost and its one question across them, so totals never double count.
- **CSV is safe to open in a spreadsheet.** Text cells that start with `=`, `+`, `-`, `@`, a tab or a carriage return get a leading apostrophe.
- **Quality shows what admins may see by role.** The thumbs-down list includes the question, answer and sources, because fixing a bad answer needs them. This text is returned to the admin page only, never logged or sent to telemetry.
- **Audit paging uses the last row's timestamp.** Two rows with exactly the same timestamp that straddle a page boundary could be skipped; this is only likely for rows written in one transaction. Reading the audit log is not itself audited.
- **Routes.** The sidebar's `/users`, `/collections`, `/quality`, `/usage` and `/audit` are the real paths; `/admin/<page>` redirects to them.
- **Not done:** the monthly cost budget per collection that blocks new questions (milestone 11), and an export of the audit log.

## Milestone 10: Azure

- **Built and tested, not deployed.** No Azure subscription was available to the build, so the templates compile (`az bicep build`, in CI) and every Azure client is tested against a stand-in: Blob Storage against the Azurite emulator through the real SDK, AI Search and Service Bus against in-memory fakes of their interfaces. The milestone's own "done" condition (staging running on Azure from the pipeline, a rollback restoring the previous revision) has therefore **not** been demonstrated; the rollback script is tested against a fake `az`. Expect small fixes on the first real deployment.
- **Azure AI Search runs two filtered queries, not one hybrid query.** The spec suggests one hybrid query, but that cannot report each list's own rank and score, which the "why this passage" panel and the shared contract tests need. So the meaning query and the keyword query are sent separately (both carrying the collection filter, and the vector query repeating it because a vector-level filter replaces the global one) and merged here with the same Reciprocal Rank Fusion as the local backend. Cost: two calls per question.
- **Azure's keyword statistics are index-wide.** The local backend computes BM25 over only the collections a person may read; Azure computes it over the whole index. No text crosses collections, but scores can be nudged by words in documents a person cannot read. The one contract test that checks score invariance is skipped for Azure on purpose, with the reason in the test.
- **The embedding size is part of the index name** (`retriv-chunks-384`), because an AI Search vector field's size is fixed at creation. Changing the size starts a new empty index; the old one is left in place. New and removed passages become searchable a moment after the write.
- **Service Bus is a wake-up signal, not the job store.** Jobs stay in the Postgres table (the Documents page reads their progress there, and workers claim them with `SKIP LOCKED`). A message is sent after the upload commits so an idle worker starts at once and Container Apps can scale the worker on queue length; a lost message only delays a job until the next poll. This keeps one source of truth and avoids half-committed jobs.
- **One managed identity, no keys.** Storage, search, Service Bus, the registry and Key Vault are reached with a user-assigned identity; shared-key and local auth are switched off. The few real secrets (database URL, Redis URL, app keys, model keys) are Key Vault references. The Redis URL does contain its access key, because Azure Cache for Redis Basic needs one; it lives only in Key Vault.
- **Revisions are kept side by side.** Rollback moves traffic to the previous revision (API, web) or swaps the worker's revision; it never redeploys. Database changes are additive so old code works with the new schema.
- **Migrations take a Postgres advisory lock** (`python -m db.migrate`), so several replicas starting together take turns instead of racing.
- **Production deploys the digests staging ran.** The tag workflow refuses a commit that was never built, and requires CI (including the eval gate) to have passed on that exact commit.
- **No FastAPI auto-instrumentation package.** It is a pre-release dependency; the spans the spec names are created by hand in `core/telemetry.py` and the code, which also lets the app drop any attribute that could carry text.
- **Not done:** deployment to real Azure, a private network for Postgres, and private endpoints for the other services.

## Milestone 11: hardening

- **Gaps found by auditing the security table, now closed:** the API and web server sent no security headers; there was no host allowlist; only sign-in was rate limited (not asking, uploads or settings changes); and there was no collection budget. Each is now enforced and tested (`docs/security.md` maps every requirement to its code and test).
- **Limits are fixed windows per person:** a minute for asking and for changes, a day for the daily cap. A fixed window allows a short burst at a window boundary; that is accepted for simplicity. The in-memory limiter used in tests had a bug where checks of one window size deleted counters of another; it now expires each counter on its own schedule (Redis, used in production, never had it).
- **A budget blocks a question when any collection it would search is used up.** The user can narrow the scope or an admin can raise the budget. Spending is this month's usage events, split evenly when one answer searched several collections. It is an estimate (token counts and prices are placeholders), so treat a budget as a brake, not a bill.
- **The web policy allows inline styles** because the interface sets a few `style` attributes; scripts are never inline. API responses get the strictest policy since they are only JSON.
- **`python -m api.reindex` rebuilds the search index** from Postgres and the stored files, for restores.
- **The load test measures the app, not a model vendor** when run against the offline stand-in, and the 15-minute target against real models has not been run.
- **Not an audit by an outside party**; the accessibility check is automated axe checks plus keyboard-only tests, not a screen-reader session with real users.

## Package split: `rag/` and `core/`

- **`rag/` holds retrieval and answering logic; `core/` holds shared platform pieces.** `rag/` is the pipeline, chunking, search backends, rerank, answer, evidence, passages, memory, retrieval settings and the model providers. `core/` is the parsing sandbox, the file stores, telemetry, pricing and the CLI. The move changed import paths only, not behaviour. `rag/` may import `core/` (for telemetry); `core/` does not import `rag/`, except `core/cli.py`, which drives the pipeline.

## Security hardening (2026-12-14)

Closing the findings in `docs/security/`. What was chosen, and what was left alone on purpose.

- **The app logs in to Postgres as `retriv_app`, not as the owner.** Migrations and the creation of that login run in a
  one-off `migrate` service that alone holds the owner's password (the API's start command no longer migrates). The
  login can insert and read `audit_log` but not update, delete or truncate it, owns nothing, and is not a superuser.
  Cost: one more container, a `RUNTIME_DB_PASSWORD` in `.env` (generated by `retriv.sh`), and a migrate step that must
  succeed before the API starts.
- **The owner's password is kept out of the API and worker with `environment:`, not by splitting `.env`.** Compose lets
  `environment` override `env_file`, so `POSTGRES_PASSWORD` is set to empty for them while the migrate and Postgres
  services still read the real value for interpolation. This avoided a second secrets file and a migration of existing
  VMs; a test pins it.
- **The worker has no route to Redis.** It never used it. It sits on a Postgres-only internal network plus the one that
  reaches model vendors, so a hostile file parsed there cannot poison the answer cache. The parser's own network
  block is still the in-process patch (M2): a kernel-level one needs container privileges this stack does not grant.
- **Rate limits fall back to a per-process limiter** when Redis is down, instead of failing open or closed. Failing
  closed would take answers down with the cache; the fallback keeps a ceiling, per process.
- **An unknown model is billed at the highest known price, not at zero.** A typo or a new model then overstates spend
  rather than hiding it from the budgets; `MODEL_PRICES_JSON` sets real prices.
- **The stand-in model is still allowed in production.** The VM runs that way until a key is set, and refusing it would
  stop that deployment from starting. The notice and the provider in each answer's `done` event stay.
- **Lockout stays per account.** A per-source lock would let a patient attacker try from many addresses. The lock is
  audited, the address in the audit row is now trustworthy, and an operator can clear it with `unlock`.
- **Admin two-step codes are opt-in (`REQUIRE_ADMIN_TOTP`).** Turning it on by default would lock out the bootstrap
  admin and break the browser checks the deploy runs; turn it on once admins have enrolled.
- **The bootstrap admin's password change is not forced.** The deploy generates that password and its browser checks
  sign in with it; forcing a change would break them. The generated password is kept in a mode-600 file.
- **No required reviewers on `production`.** A single maintainer would approve their own deploys. The environment does
  only accept deployments from `main`.
- **`retriv.sh prune` leaves Docker's build cache alone.** The cache is shared by everything on the VM; pipeline
  releases are pulled, not built, so there is little of ours in it.
- **The embedding model is pinned by checksum, not by downloading a fixed revision.** fastembed takes no revision, so the
  build downloads and then compares the files' SHA-256 with `models.lock.json`; a change on the Hub fails the build and
  a maintainer decides.
- **Azure Container Apps is not the deployment.** The VM is, and it counts as the Azure deployment. The templates stay as
  a reference; the audit's Azure findings (D12) are marked not applicable rather than fixed.
- **pip-audit ignores GHSA-rr9w-vmjp-9cg9 (Pillow, CVE-2026-137940) until a fix ships.** It affects ImageMath integer
  divide and modulo only, Pillow 13.0.0 is the newest release, and it reaches us only as a dependency of faiss-cpu,
  huggingface-hub and onnxruntime; no Retriv code imports PIL. Remove the `--ignore-vuln` in `ci.yml` and
  `security-weekly.yml` when Dependabot offers a fixed Pillow.
