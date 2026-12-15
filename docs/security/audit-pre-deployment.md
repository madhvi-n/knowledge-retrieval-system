# Security Audit: Pre-Deployment Findings

**Phase:** Pre-deployment (code, dependencies, repository: what leaves the developer's machine)
**Codebase:** Retriv (`knowledge-retrieval-system`): FastAPI API, worker, React web app, Postgres, Redis
**Audit date:** 2026-12-12
**Method:** Static code review, no exploit was run. Working tree at commit `ada59a7`. One behaviour (D5 in the during file) was reproduced in a scratch copy outside the repo.
**Related:** [audit-during-deployment.md](audit-during-deployment.md) (building, installing, configuring, starting) | [audit-post-deployment.md](audit-post-deployment.md) (running, operations, monitoring, upkeep)

**Confidence legend:** **Confirmed** = read directly in the code or config. **Plausible** = follows from what was read, but depends on something not visible (settings, runtime, repo visibility). **Unverified** = could not be checked from the files.
**Status legend:** **OPEN** = still true in the working tree. **FIXED** = already corrected. **Documented** = the project already lists it as a known gap, but it is still open.
**ID legend:** H = high, M = medium, L = low, S = suggestion (hardening idea, no concrete weakness).
**Status update (2026-12-14):** findings fixed since the audit say **FIXED** (or **PARTLY**, with what is left) and name what changed; **OPEN** means nothing has changed; **Not applicable** means the thing audited is no longer used. File and line references in **Where** describe the audited commit (`ada59a7`) and have moved. Items that need a person or infrastructure rather than code (a subscription role, off-VM storage, vendor terms) are named as such.

Nothing severe (no default password, no secret in git, no exposed port) was found in the code, dependencies or repository. `.env` is not tracked and was never in history (`git log --all -- .env` is empty); `web/.deploy/` (the generated admin password) is ignored and untracked. Scope limit: this was a read of security-relevant paths, not a line-by-line review of all 5,800 lines of Python; I did not run `pip-audit` or `npm audit`, so I make no claim about today's CVE state of the pinned versions.

## Summary

| ID | Severity | Finding | Confidence |
| --- | --- | --- | --- |
| M1 | Medium | Rate limits (including the daily cap) fail open when Redis is unreachable | Confirmed |
| M2 | Medium | Upload parser "no network" rule is an in-process patch; nothing isolates it at container level | Confirmed |
| M3 | Medium | Failed sign-ins write the raw typed "email" into the undeletable audit log | Confirmed |
| M4 | Medium | "Insert-only" audit log can be defeated by the role the app runs as | Confirmed |
| M5 | Medium | Account lockout lets anyone lock any known account (admin included) | Confirmed |
| M6 | Medium | Embedding model weights are downloaded at build time with no revision or hash pin | Confirmed |
| L1 | Low | Dependabot does not watch Docker base images or Compose images | Confirmed |
| L2 | Low | CI has no `permissions:` block; third-party actions and scanner image pinned by mutable tag | Confirmed |
| L3 | Low | Secret scanning only runs after the push; no pre-commit hook; local `.env` is mode 644 | Confirmed |
| L4 | Low | Repo names the target: resource group, VM name, VM public IP, owner, example admin email | Confirmed |
| L5 | Low | `deploy.yml` puts step outputs straight into shell text (template injection pattern). **FIXED:** the workflow was removed | Confirmed |
| L6 | Low | `docs/security.md` does not describe the VM deployment's real gaps | Confirmed |
| L7 | Low | Local `docker-compose.yml` publishes the API and web on all interfaces | Confirmed |
| S1 | Suggestion | `DEV_LOGIN` setting is dead code | Confirmed |

## High

None found.

## Medium

### M1. Rate limits fail open when Redis is unreachable
- **Where:** [api/ratelimit.py:48-50](../../api/ratelimit.py#L48), used by [api/guards.py:68-76](../../api/guards.py#L68) and [api/routes/auth.py:60-63](../../api/routes/auth.py#L60); listed in [docs/security.md:35](../../docs/security.md#L35)
- **Attack/Risk:** Any error talking to Redis (restart, OOM, network blip, or someone able to reach the unauthenticated Redis, see D7) makes `allow()` return `True`. This covers the per-minute question limit, the per-user daily cap, the upload/settings limit and the per-address login limit. Only the Postgres-backed lockout still works.
- **Impact:** With a real model key, an authenticated user can run unlimited paid questions during an outage; login guessing is limited only by the per-account lockout. Nothing records that limits were off.
- **Fix:** Fall back to the in-process `MemoryRateLimiter` when Redis errors (limits stay on, per process), or fail closed for `/ask`. Count the event with `telemetry.count("errors", code="rate_limiter_down")` so it can alert.
- **Verify:** Unit test with a Redis client that raises: the 21st question in a minute still gets 429.
- **Status:** **FIXED.** `RedisRateLimiter` falls back to an in-process limiter when Redis errors, so limits stay on (per process, not shared) instead of switching off, and counts the event as the `rate_limiter_down` error. Test: `tests/unit/test_ratelimit.py`. Not done: an alert on that counter (needs a telemetry backend).

### M2. Upload parser network block is an in-process patch
- **Where:** [core/parsing/runner.py:18-32](../../core/parsing/runner.py#L18) (docstring says "best effort"), [docs/security.md:18](../../docs/security.md#L18) ("no network"); worker service in [deploy/vm/docker-compose.yml:45-52](../../deploy/vm/docker-compose.yml#L45)
- **Attack/Risk:** The sandbox replaces `socket.socket` and a few resolver functions inside the Python subprocess, and sets CPU and address-space limits. Native parsers (pypdf, lxml, Pillow, python-docx, openpyxl) process files uploaded by editors. A memory-safety bug in one of them, or any code running inside the subprocess, can open a socket with `ctypes` or a direct syscall. The container has full outbound network, the shared `appdata` volume (every collection's files) and, in the VM stack, an unauthenticated Redis one hop away.
- **Impact:** A hostile file could read other collections' originals and poison or read the Redis answer cache, crossing the permission boundary the product promises.
- **Fix:** Run the parser in its own container or with `unshare -n` plus a seccomp profile; give the worker only the files it needs; keep the worker on a network that cannot reach Redis (see D7).
- **Verify:** A test file whose reader tries `ctypes`-level `connect()` fails inside the sandbox.
- **Status:** **PARTLY.** The worker, which opens untrusted files, is now on its own internal network with Postgres only: it can no longer reach Redis (verified in a running stack), and it gets neither the Redis address nor its password. The parser's network block is still the in-process patch; a seccomp profile or a network-less sandbox needs container privileges this stack does not grant, so that part is an accepted residual risk. Parsing still runs with time and memory limits as an unprivileged user with every capability dropped.

### M3. Failed sign-ins store the raw typed email in the audit log
- **Where:** [api/auth.py:47-50](../../api/auth.py#L47) (`details={"reason": ..., "email": email}`); [api/schemas.py:10-13](../../api/schemas.py#L10) (`email` is a plain string up to 320 characters, not validated)
- **Attack/Risk:** People paste passwords into the email box. Every unknown-user attempt writes whatever text was sent. The audit table cannot be pruned (trigger, see M4), and the per-address limit is weak (D3).
- **Impact:** Passwords and junk persist forever in an undeletable table, visible to admins on the Audit page; the table can be inflated by anyone who can reach the login route.
- **Fix:** Store the email only when it matches a user, or a hash otherwise; truncate to 64 characters; keep `user_id` for known accounts.
- **Verify:** Test that a failed login for `not-an-email` leaves no raw text in `audit_log.details`.
- **Status:** **FIXED.** A failed sign-in for an unknown account stores only a 16-character SHA-256 fingerprint of what was typed (`email_sha256`), never the text; known accounts are recorded by `user_id`. Test: `tests/api/test_break_glass.py`.

### M4. "Insert-only" audit log is defeated by the app's own database role
- **Where:** trigger in [db/migrations/versions/0001_initial_schema.py:259-273](../../db/migrations/versions/0001_initial_schema.py#L259) (row-level `BEFORE UPDATE OR DELETE` only); superuser role in [deploy/vm/docker-compose.yml:57-58](../../deploy/vm/docker-compose.yml#L57) and the Bicep admin login in [infra/main.bicep:81](../../infra/main.bicep#L81)
- **Attack/Risk:** The API, the worker and the migrations all use one role, which owns the table (the VM role is a Postgres superuser). `TRUNCATE` is not blocked, and the owner can `DROP TRIGGER`. Parameterised SQL makes injection unlikely; the risk is a compromised app or worker.
- **Impact:** The audit trail is tamper-evident only against casual edits, not against the process it audits.
- **Fix:** Two roles: a migration role (owner) and a runtime role with `INSERT, SELECT` on `audit_log` only and no superuser; add a `BEFORE TRUNCATE` trigger; export rows off the VM (see P11).
- **Verify:** As the runtime role, `TRUNCATE audit_log` and `DROP TRIGGER` fail.
- **Status:** **FIXED.** Migration 0006 adds a `BEFORE TRUNCATE` trigger. The API and worker now connect as a limited login, `retriv_app` (`db/roles.py`): it can read and write the app's tables but only read and insert in `audit_log`, owns nothing (so it cannot drop the triggers or alter the schema), and is not a superuser. The owner's credentials are held only by a one-off `migrate` service; the app containers get a blank owner password. Tests: `tests/integration/test_audit_role.py` (against real Postgres) and `tests/unit/test_deploy_config.py`; also checked in a running stack, including after a backup and restore. Not done: a scheduled copy of the log off the VM (`python -m api.users export-audit` produces it).

### M5. Lockout lets anyone lock any known account
- **Where:** [api/auth.py:56-70](../../api/auth.py#L56); settings [api/config.py:37-39](../../api/config.py#L37)
- **Attack/Risk:** Five wrong passwords lock the account for 15 minutes, with no per-source condition. Repeating this every 15 minutes keeps an admin out indefinitely. The per-address limit (10 a minute) does not help here (and is forgeable or shared, see D3). `api.users` only has `create-admin`, so the sole admin's recovery is creating a new admin by CLI.
- **Impact:** Denial of service against named users; most serious for the only admin.
- **Fix:** Lock per (account, source address) or add increasing delay instead of a hard lock; alert on `account_locked` for admins; document the break-glass command.
- **Verify:** Test that failures from address A do not block a correct sign-in from address B.
- **Status:** **MITIGATED (accepted trade-off).** A lockout is still per account, so someone who knows an email can lock it for 15 minutes. What changed: the lock is audited (`account_locked`), the address in the audit row is now trustworthy (D3), and an operator can clear it at once with `python -m api.users unlock --email ...` (also the break-glass for the only admin; test in `tests/api/test_break_glass.py`). A per-source lock was not built: it would let a patient attacker guess from many addresses.

### M6. Embedding model weights are not pinned
- **Where:** [Dockerfile:8-14](../../Dockerfile#L8) (`TextEmbedding('BAAI/bge-small-en-v1.5')` fetched from Hugging Face at build, retried up to five times); also [ci.yml:46-53](../../.github/workflows/ci.yml#L46)
- **Attack/Risk:** The build takes whatever the Hub serves for that name today: no revision, no checksum. The files are loaded by onnxruntime inside the API and worker images. The VM now builds this on every deploy (see D9).
- **Impact:** A changed or poisoned upstream model changes retrieval silently (relevance threshold 0.64 is tuned to this exact model) and widens the supply chain.
- **Fix:** Pin the revision (or vendor the model into a private store) and check a SHA-256 after download.
- **Verify:** Build fails if the checksum differs.
- **Status:** **FIXED.** `models.lock.json` records the Hugging Face repo, revision and SHA-256 of every file of the default model. `scripts/verify_model.py` runs in the image build and in CI before the evals; a different file, revision or missing file stops the build. Tests: `tests/unit/test_verify_model.py`. A model not in the lock is refused until a maintainer adds it with `--update`.

## Low

### L1. Dependabot does not watch container images
- **Where:** [.github/dependabot.yml:3-5](../../.github/dependabot.yml#L3) (pip, npm, github-actions only)
- **Risk/Impact:** `python:3.12-slim`, `node:22-alpine`, `nginx:1.27-alpine`, `postgres:16`, `redis:7`, `caddy:2` never get update PRs.
- **Fix:** Add `docker` for `/` and `/web`, and `docker-compose` for `/deploy/vm` and `/`.
- **Verify:** Dependabot shows the new ecosystems after the next run.
- **Status:** **FIXED.** Dependabot now watches `docker` (root and `web/`) and `docker-compose` (root and `deploy/vm/`), as well as pip, npm and GitHub Actions.

### L2. CI permissions and action pinning
- **Where:** [.github/workflows/ci.yml](../../.github/workflows/ci.yml) has no top-level `permissions:`; `uses: actions/checkout@v4` and similar tags throughout; [ci.yml:138](../../.github/workflows/ci.yml#L138) (gitleaks image tag), [ci.yml:141](../../.github/workflows/ci.yml#L141) (`aquasecurity/trivy-action@v0.36.0`); [evals-nightly.yml:15](../../.github/workflows/evals-nightly.yml#L15) exposes `ANTHROPIC_API_KEY` to every step of the job
- **Risk/Impact:** Token scope depends on the repository default (may be read-write). A moved tag in a third-party action runs new code with the job's token; in the nightly job, with the Anthropic key.
- **Fix:** `permissions: contents: read` at the top of every workflow; pin third-party actions to commit SHAs (Dependabot keeps them current); give the key only to the step that needs it.
- **Verify:** `zizmor .github/workflows` or `actionlint` reports no `excessive-permissions` or `unpinned-uses`.
- **Status:** **FIXED.** Every workflow has `permissions: contents: read` at the top; every third-party action is pinned to a commit hash (Dependabot keeps them current); checkouts no longer persist the token; the gitleaks, Postgres and Azurite images are pinned by digest; the nightly workflow gives `ANTHROPIC_API_KEY` only to the step that calls Claude. `zizmor` and `actionlint` report nothing (the deliberate `workflow_run` trigger is annotated).

### L3. Secret scanning is after-the-fact; local `.env` is world-readable
- **Where:** [ci.yml:131-138](../../.github/workflows/ci.yml#L131) (gitleaks runs in CI); no `.pre-commit-config.yaml`; `.env` in the working copy is mode 644 and holds a populated provider key (value not read)
- **Risk/Impact:** A key that is committed is already on the remote when CI notices; other local accounts can read `.env`.
- **Fix:** gitleaks as a pre-commit and pre-push hook; `chmod 600 .env`.
- **Verify:** A test commit containing a fake key is refused locally.
- **Status:** **PARTLY.** `.pre-commit-config.yaml` runs gitleaks on commit and push; install it once with `pre-commit install --hook-type pre-commit --hook-type pre-push` (a local step nobody can do for you). The local `.env` is mode 600.

### L4. Repository names its own target
- **Where:** [web/e2e-deploy/vm.ts:5-7](../../web/e2e-deploy/vm.ts#L5) (resource group, VM name, folder), [deploy/vm/.env.example:5,8](../../deploy/vm/.env.example#L5) (VM public IP embedded in the `sslip.io` hostname), [docs/deployment.md:66-69](../../docs/deployment.md#L66) (GitHub owner/repo, resource group), [web/e2e-deploy/deploy.spec.ts:11](../../web/e2e-deploy/deploy.spec.ts#L11) (a personal default admin email)
- **Risk/Impact:** If the repository is visible beyond the team (visibility Unverified), it hands out a live address and the admin account name to attack.
- **Fix:** Move these to repository variables or a git-ignored local file; use a neutral example hostname.
- **Verify:** a search of tracked files for the resource group, VM name, folder name, public IP and personal email returns nothing (the audit files themselves use placeholders).
- **Status:** **FIXED** by commit 5df8c4c (unchanged): the repository names no resource group, VM, address or owner.

### L5. Template injection pattern in `deploy.yml` (workflow since removed)
- **Where:** [.github/workflows/deploy.yml:76](../../.github/workflows/deploy.yml#L76), [:148-149](../../.github/workflows/deploy.yml#L148) (`${{ steps.*.outputs.* }}` inside `run:`)
- **Risk/Impact:** Values come from `az` queries (registry name, image digest), not from users, so exploitation is unlikely, but the pattern is what zizmor flags and it breaks if a value ever contains shell characters.
- **Fix:** Pass them through `env:` and use `"$VAR"`.
- **Verify:** zizmor `template-injection` is clean.
- **Status:** **FIXED.** `deploy.yml` was removed. `deploy-vm.yml` passes every value through `env:`, including the digests it records.

### L6. `docs/security.md` does not describe the VM deployment
- **Where:** [docs/security.md:22,28-37](../../docs/security.md#L22) (secrets "from the environment or Key Vault"; known gaps list Azure items only)
- **Risk/Impact:** A reader would assume Key Vault, managed Postgres backups and a private database. The VM stack has an `.env` file, no backups, a superuser database role, an unauthenticated Redis and a stand-in model option (see the other two files).
- **Fix:** Add a "Single-VM deployment" section listing the open items by ID.
- **Verify:** Each open D and P item appears in Known gaps.
- **Status:** **FIXED.** [docs/security.md](../security.md) has a "Single-VM deployment" section, and its known gaps list every item still open by ID.

### L7. Local compose binds the API and web on every interface
- **Where:** [docker-compose.yml:28](../../docker-compose.yml#L28) (`8000:8000`), [:51](../../docker-compose.yml#L51) (`5173:80`), [:7](../../docker-compose.yml#L7) (DB password `retriv`)
- **Risk/Impact:** On a shared or public network the development API (interactive docs on, host allowlist off, `COOKIE_SECURE=false`) is reachable by others. Postgres and Redis are not published (good).
- **Fix:** `127.0.0.1:8000:8000` and `127.0.0.1:5173:80`.
- **Verify:** `lsof -iTCP:8000 -sTCP:LISTEN` shows 127.0.0.1 only.
- **Status:** **FIXED.** The development `docker-compose.yml` publishes the API and web on `127.0.0.1` only.

## Suggestions

### S1. Remove the dead `DEV_LOGIN` setting
- **Where:** [api/config.py:16,120](../../api/config.py#L16); no other code reads it (searched `api`, `core`, `rag`, `worker`, `db`).
- **Why:** A flag named like an auth bypass that does nothing invites a future one that does. Delete it, or add a test that fails if anything reads it.
- **Status:** **FIXED.** The `DEV_LOGIN` setting and its start-up check are gone, along with the README rows that mentioned it.

## Already handled (verified in code; see [docs/security.md](../../docs/security.md))

- Security headers on every response, outermost middleware ([api/guards.py:16-43](../../api/guards.py#L16)); nginx adds its own CSP for the page ([web/nginx.conf:24-27](../../web/nginx.conf#L24)).
- Host allowlist, required in production ([api/config.py:127](../../api/config.py#L127), [api/guards.py:52-65](../../api/guards.py#L52)).
- CSRF token (HMAC per session) plus Origin and Sec-Fetch-Site checks on unsafe methods ([api/deps.py:57-58,91-104](../../api/deps.py#L57)); no CORS.
- Passwords: Argon2id, 12-character minimum, common-password check; constant-work dummy hash for unknown users ([api/security.py](../../api/security.py), [api/auth.py:52-54](../../api/auth.py#L52)); TOTP replay protection; sessions stored as SHA-256 of a random token, HttpOnly, SameSite=Strict, idle and absolute expiry, ended on password change, role change and disable ([api/auth.py:91-132](../../api/auth.py#L91), [api/routes/admin.py:88](../../api/routes/admin.py#L88)).
- Production start-up refuses weak settings (cookie flag, missing hosts, dev login) ([api/config.py:117-152](../../api/config.py#L117)).
- Parameterised SQL (test in `tests/unit/test_security_static.py`), no pickle, uploads typed by content with size/page caps.
- Hash-locked Python dependencies (`--require-hashes`, [Dockerfile:5](../../Dockerfile#L5)), `npm ci`, pip-audit, npm audit and Trivy in CI, Dependabot for pip, npm and actions.
- Audit trigger exists and is tested (but see M4). Question and answer text is kept out of logs and traces ([core/telemetry.py:25-26](../../core/telemetry.py#L25)).
- `.env`, `web/.deploy/` and `data/` are git-ignored; the Playwright copy excludes `.env` and `web/.deploy` ([web/e2e-deploy/vm.ts:64-67](../../web/e2e-deploy/vm.ts#L64)); no first-user or default password exists (`create-admin` prompts or reads stdin, [api/users.py](../../api/users.py)).
