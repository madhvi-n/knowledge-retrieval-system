# Security Audit: Post-Deployment Findings

**Phase:** Post-deployment (running, operations, monitoring, upkeep of the Retriv stack on the shared VM)
**Codebase:** Retriv (`knowledge-retrieval-system`): runtime behaviour of the API, worker, Redis, Postgres and web app as deployed by `deploy/vm/`
**Audit date:** 2026-12-12
**Method:** Static code review, no exploit was run. Working tree at commit `ada59a7`. Nothing was observed on the live VM, so "what is running" is inferred from the compose file, the Playwright spec and [docs/deployment.md](../../docs/deployment.md). Another app shares the VM; only Retriv's own files were reviewed.
**Related:** [audit-pre-deployment.md](audit-pre-deployment.md) (code, dependencies, repository) | [audit-during-deployment.md](audit-during-deployment.md) (building, installing, configuring, starting)

**Confidence legend:** **Confirmed** = read directly in the code or config. **Plausible** = follows from what was read, but depends on something not visible (live settings, VM setup). **Unverified** = could not be checked from the files.
**Status legend:** **OPEN** = still true in the working tree. **FIXED** = already corrected. **Documented** = already listed as a known gap but still open.
**ID legend:** P = found about running and keeping the system. Cross-references use IDs from the other two files (M = pre, D = during).
**Status update (2026-12-14):** findings fixed since the audit say **FIXED** (or **PARTLY**, with what is left) and name what changed; **OPEN** means nothing has changed; **Not applicable** means the thing audited is no longer used. File and line references in **Where** describe the audited commit (`ada59a7`) and have moved. Items that need a person or infrastructure rather than code (a subscription role, off-VM storage, vendor terms) are named as such.

Plainly: **there is no backup of any kind for the data on the VM (P1)**, and the deployment currently answers with an offline stand-in model that looks like a real one (P4). Nothing in this file is an exposed port or a default password.

## Summary

| ID | Severity | Finding | Confidence |
| --- | --- | --- | --- |
| P1 | High | No backup, retention or tested restore for `pgdata` and `appdata` (users, TOTP secrets, audit log, documents, index) | Confirmed |
| P2 | Medium | No ceiling on spend: limits fail open, caps are per user, budgets are optional and checked only before an answer | Confirmed |
| P3 | Medium | Cost figures are placeholders; unknown models count as zero, so budgets can never trip for them | Confirmed |
| P4 | Medium | The stand-in model is allowed in production, deployed that way today, and indistinguishable from a real one | Confirmed |
| P5 | Medium | No monitoring, alerting, uptime check or log/disk management on the VM | Confirmed |
| P6 | Medium | Dependency and image CVE checks only run when code changes; running images are never refreshed | Confirmed |
| P7 | Medium | Admin accounts: two-step sign-in not enforced, bootstrap admin never forced to change the generated password, no second admin | Confirmed |
| P8 | Medium | Key rotation and incident response: the runbook is wrong about `SECRET_KEY`; no way to end all sessions; single TOTP key | Confirmed |
| P9 | Medium | Analytics and session replay: masking is a selector list, third-party script origins are allowed by the CSP | Confirmed / Plausible |
| P10 | Medium | Model-vendor data flow: question plus document passages leave the VM on every answer; no data classification or vendor terms recorded | Confirmed / Unverified |
| P11 | Low | Audit log: no export, no retention policy, cannot be pruned, no alerting on sensitive events | Confirmed |
| P12 | Low | Ownership and lifecycle: personal folder names, empty "who to ask" table, hostname tied to a VM public IP on a training VM | Confirmed / Unverified |

## High

### P1. No backup, retention or tested restore
- **Where:** data in named Docker volumes on the VM disk: [deploy/vm/docker-compose.yml:37,51,60,66](../../deploy/vm/docker-compose.yml#L37) (`appdata`, `pgdata`); a search of the whole repository (scripts, workflows, docs, Compose) finds no `pg_dump`, snapshot, volume copy or backup job for the VM stack. The only restore guidance, [docs/runbook.md:36](../../docs/runbook.md#L36) (14-day point-in-time restore), belongs to the managed Postgres in the Bicep template, which has never been deployed. [docs/deployment.md:34,58](../../docs/deployment.md#L34) says rollback is code only and "data is never changed".
- **Attack/Risk:** Everything stateful is one copy on one disk: users and Argon2 hashes, TOTP secrets (encrypted with a key that lives only in the VM's `.env`, D10), sessions, the audit log, usage and budgets, conversations, every uploaded original (`/data/files`) and the local search index (`/data/index`, derived but slow to rebuild). Ways to lose it: a bad migration (D4), disk full (P5), someone's `docker system prune --volumes` on the shared host while the stack is stopped, `docker compose down -v` or `DEPLOY_ACTION=down` (D13), VM reimage or deletion (P12), ransomware or a mistaken command by the other app's operators.
- **Impact:** Permanent loss of all documents and accounts; the audit trail disappears with the database. Retention: none. A restore has never been tried. Note the pair must be restored together: a database without `appdata` leaves documents that cannot be reprocessed.
- **Fix:** Nightly `pg_dump -Fc` plus a tar of `appdata`, copied off the VM to storage with soft delete and immutability (for example Azure Blob), keep 14 daily and 8 weekly; take one before every deploy (D4); keep a sealed copy of `.env` secrets in Key Vault; enable Azure VM backup as a second layer; run a restore drill into a scratch Compose project and record the date.
- **Verify:** Delete the scratch project's volumes, restore from last night's files, sign in, open a document, ask a question. Alert if the newest backup is older than 26 hours.
- **Status:** **PARTLY.** Backup and restore exist and keep the database protections (commit 42c91c3; checked again in a running stack). Still open, and needing infrastructure or a person: copying backups off the VM, a recorded restore drill, an alert on a stale backup, and Azure VM backup.

## Medium

### P2. No ceiling on spend
- **Where:** [api/ratelimit.py:48-50](../../api/ratelimit.py#L48) (fail open, M1); per-user caps [api/config.py:31-33](../../api/config.py#L31) and [api/routes/ask.py:37-38](../../api/routes/ask.py#L37); budgets are per collection and optional ([db/models.py:95](../../db/models.py#L95), default none) and only checked before an answer starts ([ask.py:42](../../api/routes/ask.py#L42)); VM defaults 10 a minute and 200 a day per user ([deploy/vm/.env.example](../../deploy/vm/.env.example))
- **Attack/Risk:** The daily cap is per user, so total spend grows with the number of accounts. During any Redis problem the limits stop applying. Budgets default to unlimited, and several questions started together all pass the check before any cost is recorded. No spend limit at the vendor is mentioned anywhere.
- **Impact:** A leaked session, a loop or a busy week can produce an unbounded bill once a real key is added (the key is not set today, P4).
- **Fix:** Set a monthly spend limit on the Anthropic workspace; give new collections a default budget; add a global daily ceiling (sum of today's `usage_events`); fail closed or fall back to the in-process limiter when Redis is down (M1).
- **Verify:** With a test key and a tiny budget, ten parallel questions stop at the budget plus at most the in-flight ones.
- **Status:** **FIXED in code.** Limits no longer switch off when Redis is down (M1). `DAILY_SPEND_LIMIT_USD` adds a ceiling for everyone together, `NEW_COLLECTION_BUDGET_USD` gives new collections a monthly budget, and unknown models are billed at the highest price (P3). Tests in `tests/api/test_hardening.py`. For you to do: set a monthly spend limit on the model vendor account, and set the two values in the VM's `.env`.

### P3. Cost figures are placeholders
- **Where:** [core/pricing.py:1-5,22-32](../../core/pricing.py#L1) ("PLACEHOLDER PRICES"; unknown models cost 0.0); `MODEL_PRICES_JSON` is not in [deploy/vm/.env.example](../../deploy/vm/.env.example); budget sums `cost_usd` in [api/budget.py:18-31](../../api/budget.py#L18)
- **Risk/Impact:** The Usage page and every budget show estimates from illustrative prices. Any model id missing from the table, or a vendor price change, makes spend invisible: budgets never trip because the cost is zero.
- **Fix:** Set real prices through `MODEL_PRICES_JSON`; treat an unknown model as an error (block or log loudly) instead of 0; reconcile monthly against the vendor invoice.
- **Verify:** Ask with a model id not in the table: the answer is refused or an alert fires.
- **Status:** **FIXED.** A model with no price is billed at the highest known price instead of zero and counted as `unknown_model_price`; local embedding models are listed as free; `MODEL_PRICES_JSON` is documented in the VM template and the README. The built-in prices are still placeholders until real ones are set there.

### P4. The stand-in model is allowed in production and looks real
- **Where:** [web/e2e-deploy/deploy.spec.ts:85-88](../../web/e2e-deploy/deploy.spec.ts#L85) (no key means `ANSWER_PROVIDER=fake`); [docs/deployment.md:13](../../docs/deployment.md#L13) (running that way now); [api/config.py:117-152](../../api/config.py#L117) (`check_startup` does not reject `fake`, even in production); [rag/providers/fake.py:1-5,35-45](../../rag/providers/fake.py#L1) (quotes the first sentence of two passages and cites them as `[1] [2]`); no mention in the web app (searched `web/src`, non-test files)
- **Attack/Risk:** Users see ordinary cited answers that are not model output. The quality gate in CI also runs on this stand-in ([ci.yml:31-32](../../.github/workflows/ci.yml#L31)), so green CI says nothing about real answer quality.
- **Impact:** People may rely on extractive snippets as if a model had reasoned over the documents; a later switch to Claude changes behaviour and cost without any record of which provider produced which answer.
- **Fix:** Refuse `fake` when `APP_ENV=production` unless `ALLOW_FAKE_MODEL=true`; show a visible banner and mark such answers in the response; store the provider name on usage events.
- **Verify:** Start with `APP_ENV=production ANSWER_PROVIDER=fake`: the API refuses, or every answer carries the banner.
- **Status:** **PARTLY.** The web app shows a notice when production answers with the stand-in (commit 55c0c5e), and every answer's `done` event carries the provider. Refusing the stand-in in production was not done on purpose: the VM is running that way now and would stop starting.

### P5. No monitoring, alerting or disk management on the VM
- **Where:** telemetry is off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set ([core/telemetry.py:59-62](../../core/telemetry.py#L59)) and it is not in [deploy/vm/.env.example](../../deploy/vm/.env.example); alerts in [docs/runbook.md:44-72](../../docs/runbook.md#L44) exist only in the Bicep template; `restart: unless-stopped` on every service ([docker-compose.yml](../../deploy/vm/docker-compose.yml)); no `logging:` limits (D8); [retriv.sh:54](../../deploy/vm/retriv.sh#L54) prunes release folders but never images or build cache
- **Attack/Risk:** A crash-looping API or worker, a failing model key, Redis down (rate limits silently off, only a log warning, [ratelimit.py:49](../../api/ratelimit.py#L49)) and repeated lockouts all go unnoticed. Each deploy builds images of well over a gigabyte (Python deps plus the embedding model) and leaves the old layers; container logs grow without bound. A full disk stops Retriv and also the other app on the same VM.
- **Impact:** Outages and attacks discovered by users; a disk-full incident that spreads to a neighbour.
- **Fix:** Log rotation in Compose; a weekly `docker image prune` and `docker builder prune --filter until=168h` limited to this project's images; disk and container-restart alerts (Azure Monitor agent or a simple cron to Teams/email); an external uptime check against a deep readiness route (D11); set the OTLP endpoint so the runbook's metric alerts exist.
- **Verify:** Stop the worker: an alert arrives within 15 minutes. `df -h /var/lib/docker` stays below an agreed threshold after ten deploys.
- **Status:** **PARTLY.** `retriv.sh prune` removes this project's unused images (not the shared build cache), and logs rotate (D8). Alerts and an external uptime check need a monitoring service; the metrics exist once `OTEL_EXPORTER_OTLP_ENDPOINT` is set.

### P6. CVE checks only happen when code changes
- **Where:** [ci.yml:2](../../.github/workflows/ci.yml#L2) (push and pull request only, no schedule); pip-audit [ci.yml:29](../../.github/workflows/ci.yml#L29), npm audit [:85](../../.github/workflows/ci.yml#L85), Trivy [:141-142](../../.github/workflows/ci.yml#L141) with `ignore-unfixed: true`; [retriv.sh:41](../../deploy/vm/retriv.sh#L41) (`up -d --build` without `--pull`; `postgres:16`, `redis:7`, `caddy:2` are never re-pulled); [.github/dependabot.yml](../../.github/dependabot.yml) (no Docker ecosystem, L1 in the pre file)
- **Attack/Risk:** A vulnerability published next month is found only when someone next pushes. The VM keeps the base images it first pulled, indefinitely. Dependabot opens weekly pull requests, but nothing deploys them unless a person merges. `STATUSLOG.md` already records unpatched OS vulnerabilities being allowed through.
- **Impact:** Long-lived known-vulnerable components on the running system. I did not run any scanner, so today's state is Unverified.
- **Fix:** A weekly scheduled workflow running pip-audit, npm audit and Trivy on a fresh build; `--pull` in the deploy build; a monthly redeploy; Dependabot for Docker and Compose; an owner for the pull requests (P12).
- **Verify:** The scheduled workflow appears in Actions and fails on a seeded vulnerable pin.
- **Status:** **FIXED.** `.github/workflows/security-weekly.yml` runs pip-audit, npm audit and Trivy on a fresh build every Monday and on request; base images are pinned by digest and Dependabot updates them. A monthly redeploy of whatever it flags is a routine task for the owner.

### P7. Admin account hygiene
- **Where:** two-step sign-in is optional for everyone ([api/routes/admin.py:23](../../api/routes/admin.py#L23) only reports the state; no check anywhere makes it mandatory for admins); bootstrap admin created with `must_change_password=False` ([api/users.py:45](../../api/users.py#L45)) and a generated password stored in plaintext on the developer's machine ([web/e2e-deploy/deploy.spec.ts:117](../../web/e2e-deploy/deploy.spec.ts#L117), mode 600); one admin only; lockout can be triggered by anyone (M5)
- **Attack/Risk:** The most powerful account has a single factor, a long-lived password in a file on a laptop, and can be locked out at will.
- **Impact:** Admin takeover or admin lockout; the admin can read every collection, change settings and the system prompt, and issue reset links.
- **Fix:** Require TOTP for the admin role (block admin actions until enrolled); set `must_change_password=True` for the bootstrap admin; create a second admin held by another person; alert on `account_locked` for admins.
- **Verify:** An admin without two-step enrolled cannot reach `/api/admin/*`.
- **Status:** **PARTLY.** `REQUIRE_ADMIN_TOTP=true` makes the admin pages need an account with two-step codes (tested; off by default so existing admins are not locked out, turn it on once they have enrolled). A locked admin can be unlocked by command (M5). Not done: a second admin (a person to appoint), and forcing the bootstrap password change, which would break the generated-password set-up.

### P8. Key rotation and incident response
- **Where:** [docs/runbook.md:38](../../docs/runbook.md#L38) claims rotating `secret-key` signs everyone out; but `SECRET_KEY` is used only to sign CSRF tokens ([api/security.py:64-65](../../api/security.py#L64), [api/deps.py:57](../../api/deps.py#L57); no other use in `api`, `core`, `worker`, `db`), while sessions are random tokens stored as SHA-256 rows ([api/auth.py:91-112](../../api/auth.py#L91)); `end_sessions` works per user only ([auth.py:135-143](../../api/auth.py#L135)); a single Fernet key for TOTP ([api/security.py:72-82](../../api/security.py#L72), no `MultiFernet`); no rotation procedure for the VM `.env` (D10)
- **Attack/Risk:** In an incident the documented step does not evict attackers: stolen session cookies stay valid until expiry (up to 7 days absolute, 8 hours idle) after "rotating the secret"; the real effect is that browser pages get 403 on their next write until reloaded. Rotating the TOTP key forces every user to re-enrol.
- **Impact:** False assurance after a suspected compromise.
- **Fix:** Correct the runbook; add an admin command `python -m api.users end-all-sessions` (a `DELETE FROM sessions`); support two TOTP keys (`MultiFernet`) so rotation does not force re-enrolment; write the VM rotation steps (edit one `.env`, `up -d` to recreate, revoke the old model key at the vendor).
- **Verify:** Rotate `SECRET_KEY` in a test stack and confirm which sessions survive; then run the new command and confirm none do.
- **Status:** **FIXED.** The runbook no longer claims rotating `SECRET_KEY` signs people out, and has the real steps. `python -m api.users end-all-sessions` signs everyone out; `TOTP_ENCRYPTION_KEY` accepts several comma-separated keys (the first encrypts, all decrypt) and `reencrypt-totp` rewrites stored secrets, so rotation does not force re-enrolment. Tests in `tests/api/test_break_glass.py`.

### P9. Analytics and session replay data flow
- **Where:** [web/src/analytics.ts:73-91](../../web/src/analytics.ts#L73) (PostHog loaded only after consent; `autocapture: false`; `capture_pageview: "history_change"`; replay masking via `maskTextSelector: ".md, .bubble, .ph-mask, textarea"`); [web/nginx.conf:24](../../web/nginx.conf#L24) (`script-src` and `connect-src` include `POSTHOG_ORIGINS`, which the template sets to `eu.i.posthog.com` and `eu-assets.i.posthog.com`, [deploy/vm/.env.example](../../deploy/vm/.env.example)); consent kept only in browser storage ([web/src/consent.ts:10-26](../../web/src/consent.ts#L10)); off unless `POSTHOG_KEY` is set (it is empty in the template)
- **Attack/Risk:** (1) The consent gate is sound, but masking is a list of class names, not "mask everything". If session recording is switched on in the PostHog project (a remote setting, not in this repo), text outside those classes, such as user emails, collection and file names and audit details on the admin pages, is recorded. (2) With analytics on, the page lets scripts from PostHog's asset host run inside the same origin as an admin session, so a compromise of that vendor becomes script execution here. (3) Page paths with document and conversation ids and the visitor's IP go to PostHog. The cookie policy is honest about analytics; no data-processing terms are recorded in the repo.
- **Impact:** Personal data and internal names in a third-party service; a third-party script in a confidential app. Off by default, so currently latent (Plausible).
- **Fix:** Keep recording disabled in the PostHog project and set `disable_session_recording: true` in code; if replay is wanted, mask all text (`maskTextSelector: "*"`) and mask admin routes; host the recorder yourself so `eu-assets` can be dropped from the CSP; record the vendor terms and region choice.
- **Verify:** With analytics on and consent given, no network request leaves for any origin other than the configured API host; an admin-page replay (if any) shows no emails.
- **Status:** **FIXED.** Session replay is switched off in code (`disable_session_recording: true`) whatever the PostHog project says, and if it is ever enabled all text is masked. Analytics remain off unless a key is set and consent is given. Not done: self-hosting the recorder to drop the vendor's asset host from the CSP (moot while replay is off).

### P10. Model-vendor data flow
- **Where:** [rag/providers/anthropic.py:21-48](../../rag/providers/anthropic.py#L21) and [rag/answer.py:19-29](../../rag/answer.py#L19) (the prompt carries the question, the chat history and the retrieved passages, from every collection the user can read, to `api.anthropic.com`); embeddings stay local with the default `huggingface` ([deploy/vm/.env.example](../../deploy/vm/.env.example)); `FALLBACK_PROVIDER` would send the same content to a second vendor ([api/config.py:62-66](../../api/config.py#L62)); scanned PDFs go to Azure Document Intelligence if configured ([config.py:84-85](../../api/config.py#L84)); no document in `docs/` records vendor terms, retention, region or a data-classification rule
- **Attack/Risk:** Whatever is uploaded can leave the VM in pieces on every question; collections have no "may be sent to a vendor" flag; retention at the vendor is not stated. Logs and traces are clean of text ([telemetry.py:25-26](../../core/telemetry.py#L25), tested). The CI evals use a synthetic corpus, so they send no real data.
- **Impact:** Confidential or personal content processed by a third party with unrecorded terms; matters as soon as real documents are loaded and a key is set.
- **Fix:** Record the vendor, the contract or terms in force, retention and region in `docs/`; add a per-collection setting to block vendor calls (answers disabled or local-only); tell uploaders in the UI; limit who can enable `FALLBACK_PROVIDER`.
- **Verify:** A collection marked "no vendor" never produces an outbound call to a model host (egress log or a test double).
- **Status:** **PARTLY.** [docs/data-handling.md](../data-handling.md) records what leaves the VM, to whom, and on which setting, and what never does. Vendor terms and retention are still unverified (they are not in the repository), and a per-collection "no vendor" switch was not built: until it is, do not load documents that must not leave the VM when a vendor key is set.

## Low

### P11. Audit log upkeep
- **Where:** insert-only trigger [db/migrations/versions/0001_initial_schema.py:259-273](../../db/migrations/versions/0001_initial_schema.py#L259) means no pruning; no export job; the log lives in the same unbacked-up database (P1); alerts do not cover `account_locked`, `login_failed` bursts or admin changes ([docs/runbook.md:44-72](../../docs/runbook.md#L44)); address column unreliable (D3), email column holds raw typed text (M3)
- **Risk/Impact:** The table only grows (every failed sign-in adds a row), cannot be trimmed without dropping the trigger, disappears with the volume, and its IP data cannot be trusted for an investigation.
- **Fix:** Nightly export of new rows to off-VM write-once storage; monthly partitions so old months can be detached under an agreed retention; alerts on bursts of `login_failed` and on `account_locked`.
- **Verify:** Compare row counts between the database and the export; trigger a lockout and confirm the alert.
- **Status:** **PARTLY.** `python -m api.users export-audit --since <date>` writes the log as JSON lines for copying off the VM; the address column is trustworthy (D3) and no longer holds typed text (M3). Not done: a scheduled off-VM copy, partitioned retention, and alerts on `login_failed` bursts and `account_locked` (needs a telemetry backend).

### P12. Ownership and lifecycle
- **Where:** project and folder named after one person and a hard-coded VM name (`web/e2e-deploy/vm.ts`, since made generic by commit 5df8c4c); "Who to ask" table empty ([docs/runbook.md:83-94](../../docs/runbook.md#L83)); a hostname built from the VM's public IP in `deploy/vm/.env.example` (since replaced by an example name)
- **Risk/Impact:** One person owns the data, the keys and the pipeline; a training VM may be deallocated or reimaged (Unverified), and a changed public IP breaks the `sslip.io` name and the certificate (Plausible, only if the address is dynamic). When that person is away, nobody can rotate a key or restore anything.
- **Fix:** Name an owner and a deputy in the runbook; move the deployment under a team name and a reserved (static) address, or a VM meant to persist; decide who approves production use of real documents.
- **Verify:** Someone other than the author completes the restore drill (P1) and a key rotation (P8) from the runbook alone.
- **Status:** **OPEN.** Needs people, not code: fill in the "Who to ask" table in the runbook and decide who owns the keys and the restore drill.

## Already handled (verified in code; see [docs/security.md](../../docs/security.md))

- Sign-in protection: lockout after five failures for 15 minutes, per-address login limit, constant-work checks for unknown users, no user enumeration in messages ([api/auth.py:47-88](../../api/auth.py#L47), [api/routes/auth.py:44,60-88](../../api/routes/auth.py#L44)).
- Sessions: random 256-bit tokens, only the hash stored, HttpOnly, SameSite=Strict, `Secure` when `COOKIE_SECURE` is on, idle (8 h) and absolute (7 days) expiry, ended on password change, role change and disable, list and end your own sessions ([api/auth.py:91-143](../../api/auth.py#L91), [api/routes/auth.py:51-57,188-213](../../api/routes/auth.py#L51)).
- Per-user rate limits and daily cap, per-collection monthly budget returning `429 budget_reached`, answers cached only for the same scope and checked against current document versions ([api/routes/ask.py:37-52](../../api/routes/ask.py#L37), [api/streaming.py:205-217](../../api/streaming.py#L205)); the VM template lowers the limits.
- Audit log is written for sign-ins, uploads, removals, settings and user changes ([api/audit.py](../../api/audit.py)), with the insert-only trigger (see M4 for its limits); questions and answers are never put in logs or traces ([core/telemetry.py:25-26](../../core/telemetry.py#L25)).
- Analytics: off unless a key is set, nothing loaded before consent, declining or withdrawing stops it and deletes `ph_` cookies and storage, event properties allow-listed to numbers and short values ([web/src/analytics.ts:64-145](../../web/src/analytics.ts#L64)); Do Not Track respected.
- Deleted documents are purged after 30 days by the worker, hourly ([worker/main.py:80-84](../../worker/main.py#L80)).
- Passages are fenced as untrusted data and answer rendering strips HTML, images and external links ([rag/answer.py:29](../../rag/answer.py#L29), `docs/security.md` row 19).
