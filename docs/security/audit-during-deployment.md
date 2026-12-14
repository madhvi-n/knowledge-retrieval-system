# Security Audit: During-Deployment Findings

**Phase:** During deployment (building, installing, configuring and starting the stack on the shared Azure VM; the Azure Container Apps path)
**Codebase:** Retriv (`knowledge-retrieval-system`): `deploy/vm/`, `.github/workflows/deploy-vm.yml`, `web/e2e-deploy/`, `web/nginx.conf`, `Dockerfile`, `infra/`, `.github/workflows/deploy.yml`
**Audit date:** 2026-12-12
**Method:** Static code review, no exploit was run. Working tree at commit `ada59a7`. D5 was reproduced by running the same shell pipeline in a scratch directory outside the repo. Nothing was run against the VM or Azure. Another app shares the VM; only Retriv's own files were reviewed.
**Related:** [audit-pre-deployment.md](audit-pre-deployment.md) (code, dependencies, repository) | [audit-post-deployment.md](audit-post-deployment.md) (running, operations, monitoring, upkeep)

**Confidence legend:** **Confirmed** = read directly in the code or config (or reproduced, where stated). **Plausible** = follows from what was read, but depends on something not visible (repo visibility, environment rules, VM setup). **Unverified** = could not be checked from the files.
**Status legend:** **OPEN** = still true in the working tree. **FIXED** = already corrected. **Documented** = already listed as a known gap but still open.
**ID legend:** D = found while shipping and configuring.
**Status update (2026-12-13):** findings fixed since the audit say **FIXED** and name the commit; anything not mentioned is still OPEN. File and line references in **Where** describe the audited commit (`ada59a7`) and have moved.

The Playwright path has run end to end against the VM; the GitHub Actions path (`deploy-vm.yml` + `retriv.sh`) and the whole Bicep/Container Apps path (`infra/`, `deploy.yml`, `rollback.yml`) have never run ([docs/deployment.md:12](../../docs/deployment.md#L12), [README](../../README.md) milestone 10). Findings about those paths are read from code only.

Nothing is published beyond the VM's loopback by default ([deploy/vm/docker-compose.yml:24](../../deploy/vm/docker-compose.yml#L24)); no default password exists (the Postgres image refuses an empty one, the three secrets are generated per VM).

## Summary

| ID | Severity | Finding | Confidence |
| --- | --- | --- | --- |
| D1 | High | Deploy workflow will deploy any commit that passed CI, including fork PR branches named `main` and any branch by manual dispatch, with root-equivalent access to the shared VM | Confirmed (pattern), Plausible (exploit) |
| D2 | Medium | Deploy identity is root on a shared VM; docs suggest sharing another app's Entra registration; two deploy paths use different Linux users | Confirmed / Plausible |
| D3 | Medium | Client address is lost or forgeable between nginx and the API (`--forwarded-allow-ips='*'`, no `X-Forwarded-For` set) | Confirmed |
| D4 | Medium | Migrations run automatically on every deploy with no backup taken first | Confirmed |
| D5 | Medium | `retriv.sh` exits 1 after a successful deploy until six releases exist | Confirmed (reproduced) |
| D6 | Medium | nginx rejects uploads over 1 MB; the app promises 25 MB per file | Confirmed |
| D7 | Medium | Redis has no password and no network separation; Postgres runs as superuser; both on one flat network with the web and worker | Confirmed |
| D8 | Medium | No container hardening, no resource limits, no log rotation on a shared VM | Confirmed |
| D9 | Medium | Images are built on the VM from floating tags; nothing built, scanned or pinned by CI is what runs; rollback rebuilds | Confirmed |
| D10 | Medium | Secrets: two `.env` copies, rotation can silently miss the live one, created world-readable then chmod'd | Confirmed |
| D11 | Medium | Deploy "healthy" check does not test the database, Redis or the worker | Confirmed |
| D12 | Medium | Azure path: broad CI role, auto-bootstrap on every merge, Postgres "allow Azure services", app uses the admin DB login | Confirmed (never run) |
| D13 | Low | Playwright `down` path deletes volumes and folder with no confirmation or backup; admin password file reaches Docker build contexts | Confirmed |
| D14 | Low | Optional public profile (Caddy) is untested and leaves the API seeing `http` | Confirmed / Unverified |

## High

### D1. The deploy workflow trusts more than "main after CI"
- **Where:** [.github/workflows/deploy-vm.yml:9-14](../../.github/workflows/deploy-vm.yml#L9) (triggers), [:30](../../.github/workflows/deploy-vm.yml#L30) (`if`), [:37-41](../../.github/workflows/deploy-vm.yml#L37) (`SHA` and checkout), [:59-62](../../.github/workflows/deploy-vm.yml#L59) (copy and run on the VM); CI triggers in [ci.yml:2](../../.github/workflows/ci.yml#L2) (`push` and `pull_request`)
- **Attack/Risk:** `workflow_run` with `branches: [main]` matches the head branch *name* of the CI run. `ci.yml` also runs on pull requests, so a pull request from a fork whose branch is called `main` produces a CI run with head branch `main`; when CI passes (the attacker controls the tests), the job checks out `workflow_run.head_sha` (the fork's code), builds it on the VM and starts it. Separately, `workflow_dispatch` deploys `github.sha` of whatever branch it was started from. Neither path checks `workflow_run.event`, the head repository, or that the commit is on `main`. The only gate is the `vm` environment, whose protection rules are not defined anywhere in the repo ([docs/deployment.md:68](../../docs/deployment.md#L68) does not ask for reviewers).
- **Impact:** Arbitrary code as `docker build` and `docker compose` with `sudo` on the shared VM (D2): full access to Retriv's data and the VM's other containers, volumes and secrets. Likelihood depends on repository visibility and fork-PR settings (Unverified); the impact is why this is High.
- **Fix:** Add to the job `if:` `github.event.workflow_run.event == 'push' && github.event.workflow_run.head_repository.full_name == github.repository`; restrict dispatch with `github.ref == 'refs/heads/main'`; in the first step, `git merge-base --is-ancestor "$SHA" origin/main`; require reviewers on the `production` environment and limit it to `main` in the environment's branch rules.
- **Verify:** Run `zizmor` (`dangerous-triggers`) and `actionlint`; open a test PR from a fork branch named `main` and confirm no deploy job starts.
- **Status:** **FIXED** by commit fb5b44e, "Deploy workflow: only deploy pushes to this repository's main, and only the commit that was built". The build job now needs a `push` run from this repository on `main` (or a manual dispatch on `refs/heads/main`), checks the commit is on `origin/main`, and the deploy job checks it checked out exactly the built sha. Still to do, in GitHub settings rather than code: required reviewers and a `main`-only branch rule on the `production` environment.

## Medium

### D2. The deploy identity is root on a shared VM
- **Where:** [deploy-vm.yml:53](../../.github/workflows/deploy-vm.yml#L53) (`--local-user "${VM_USER:-azureuser}"`), [deploy/vm/retriv.sh:22](../../deploy/vm/retriv.sh#L22) (every Docker call through `sudo`), [docs/deployment.md:64-67](../../docs/deployment.md#L64) (reuse another app's Entra app registration; role *Virtual Machine Administrator Login* = sudo), [web/e2e-deploy/vm.ts:15-18](../../web/e2e-deploy/vm.ts#L15) (Playwright signs in as the person, no `--local-user`)
- **Attack/Risk:** Whoever controls this repo's pipeline gets root on a machine that also runs another team's app. Sharing the Entra app registration with that other app also shares the credential blast radius both ways. The pipeline uses a shared local account (`azureuser`) while Playwright uses the developer's Entra login, so the two paths very likely have different home directories: the `.env` Playwright creates under its own `~/<folder>` would not exist for the pipeline's (`retriv.sh` stops with "no .env", which fails safe). Never run, so Plausible.
- **Impact:** Pipeline compromise equals VM compromise; accidental cross-effects between the two apps.
- **Fix:** A dedicated Entra app (federated subject pinned to `repo:...:environment:production`), a dedicated Linux user whose sudo is limited to `retriv.sh`, one folder and one owner for both deploy paths.
- **Verify:** `az role assignment list --assignee <client-id>` shows only the VM-scoped role; `sudo -l` for the deploy user lists only `retriv.sh`.
- **Status:** OPEN. The different-home-folder part is addressed by commit ace30d1, "deploy-vm workflow: use the VM folder's absolute path (VM_HOME) and run retriv.sh as its owner (VM_USER)" (one folder, run as its owner); the dedicated Entra app and the limited sudo are not done.

### D3. The client address is lost or forgeable
- **Where:** [docker-compose.yml:29](../../deploy/vm/docker-compose.yml#L29) (`--proxy-headers --forwarded-allow-ips='*'`), [web/nginx.conf:10-17](../../web/nginx.conf#L10) (sets `Host` and `X-Forwarded-Proto` only), [api/deps.py:38-39](../../api/deps.py#L38) (`client_ip`), uses in [api/routes/auth.py:60-63](../../api/routes/auth.py#L60) (login limit), audit rows and session list. Uvicorn 0.56 with `*` trusts the first `X-Forwarded-For` entry (`.venv/.../uvicorn/middleware/proxy_headers.py`, `get_trusted_client_address`).
- **Attack/Risk:** Through the tunnel, nginx forwards the browser's own `X-Forwarded-For` untouched and adds none of its own. A client can therefore write any address into it: bypassing the per-address login limit and forging the IP stored in the audit log and session list. Without the header, every request appears to come from the nginx container, so all users share one login bucket of 10 a minute and one person can block everyone's sign-in. (Behind the optional Caddy, Caddy overwrites the header, which hides the problem there.)
- **Impact:** Login-throttling bypass; audit and session IP data untrustworthy; shared-bucket lockout of all users.
- **Fix:** In nginx `proxy_set_header X-Forwarded-For $remote_addr;` (overwrite) and, when behind Caddy, `real_ip`; set uvicorn `--forwarded-allow-ips` to the web container's address range instead of `*`.
- **Verify:** `curl -H 'X-Forwarded-For: 1.2.3.4' .../api/auth/login` then read the audit row: the IP must not be 1.2.3.4.
- **Status:** **FIXED** by commit 78beb41, "nginx: pass the real client address and scheme to the API, and accept uploads up to the app's limit". nginx overwrites `X-Forwarded-For` with the address it saw and believes `X-Forwarded-*` only from `TRUSTED_PROXY`; uvicorn trusts `FORWARDED_ALLOW_IPS` (default: Docker's private ranges) instead of `*`. Covered by `tests/unit/test_deploy_config.py` and checked against a running nginx.

### D4. Migrations run on every deploy with nothing to go back to
- **Where:** [docker-compose.yml:29](../../deploy/vm/docker-compose.yml#L29) (`python -m db.migrate && uvicorn ...`), [retriv.sh:41](../../deploy/vm/retriv.sh#L41) (`up -d --build`), [docs/deployment.md:34,58](../../docs/deployment.md#L34) (rollback is code only, "migrations are additive")
- **Attack/Risk:** The new release migrates the live database the moment its API starts. If a migration is wrong or non-additive, `retriv.sh` restarts the old code on an already changed schema (`retriv.sh:59-61`). "Additive" is a convention with no check in CI. There is no dump before the migration and no backup at all (P1).
- **Impact:** A bad release can corrupt or lock the only copy of the data.
- **Fix:** In `retriv.sh deploy`, run `pg_dump -Fc` into `state/backups/` (keep the last N) before `up`; add a CI test that old code starts on the new schema.
- **Verify:** After a deploy, `state/backups/` holds a dump that `pg_restore --list` accepts.
- **Status:** **FIXED** by commit 42c91c3, "retriv.sh: add backup and restore commands and take a backup before every deploy after the first". `retriv.sh deploy` takes a `pg_dump -Fc` and an `appdata` archive into `backups/` (not `state/backups/`) before every deploy that follows a previous release, and refuses to deploy if that fails. Not done: the CI test that old code starts on the new schema.

### D5. `retriv.sh` reports failure after a successful deploy
- **Where:** [retriv.sh:10](../../deploy/vm/retriv.sh#L10) (`set -euo pipefail`), [:54](../../deploy/vm/retriv.sh#L54) (`ls ... | tail -n +6 | grep -vxF ... | xargs -r rm -rf`)
- **Attack/Risk:** With fewer than six releases, `tail -n +6` emits nothing, `grep -v` exits 1, and `pipefail` plus `set -e` abort the script. I reproduced this with the same lines in a scratch directory: exit status 1, the final `echo "deployed ..."` never runs. State and history were already written, so the stack is up but the workflow step is red and the "Check it answers" step is skipped ([deploy-vm.yml:62-66](../../.github/workflows/deploy-vm.yml#L62)). The same happens if every candidate is excluded.
- **Impact:** The first five deploys look failed; people learn to ignore a red deploy, which hides real failures.
- **Fix:** Append `|| true` to that pipeline (or wrap in `{ ...; } || true`).
- **Verify:** Run `retriv.sh deploy` against a VM (or a stub `docker`) with two release folders: exit 0 and "deployed" printed.
- **Status:** **FIXED** by commit 1f88883, "Deploy to the VM from container images built in CI: push API and web images to GHCR, pull them by digest over an Azure OIDC sign-in; deploy.yml now manual only". (found already corrected in the tree: the trimming pipeline ends in `|| true`; a test in `tests/unit/test_retriv_script.py` runs deploys with one and two releases and expects exit 0).

### D6. nginx refuses uploads larger than 1 MB
- **Where:** [web/nginx.conf:10-17](../../web/nginx.conf#L10) (no `client_max_body_size`; nginx default is 1 MB); promise in [api/config.py:54-55](../../api/config.py#L54) (25 MB per file, 20 files per upload) and [api/routes/documents.py:156](../../api/routes/documents.py#L156)
- **Risk/Impact:** Real documents fail with a 413 from nginx before the API sees them. The deploy test passed because its test file is tiny. This is an availability defect, not an attack. When fixed, a request may carry 20 x 25 MB, so the limit also needs thought.
- **Fix:** `client_max_body_size 30m;` on `/api/documents` locations (or the product limit times files), with matching API limits.
- **Verify:** Upload a 10 MB PDF through the tunnel.
- **Status:** **FIXED** by commit 78beb41, "nginx: pass the real client address and scheme to the API, and accept uploads up to the app's limit". `client_max_body_size 520m` (20 files x 25 MB plus form overhead); a test compares it with the app's `max_upload_mb * max_files_per_upload`. The optional Caddy profile sets no body limit.

### D7. Redis and Postgres hardening
- **Where:** [docker-compose.yml:53-65](../../deploy/vm/docker-compose.yml#L53) (`redis:7` with no password, `postgres:16` with `POSTGRES_USER: retriv`, which the image makes a superuser); single default network shared by web, api, worker, postgres and redis; Redis use in [api/cache.py:35-53](../../api/cache.py#L35) (cached answers, full text) and [api/ratelimit.py:35-51](../../api/ratelimit.py#L35)
- **Attack/Risk:** Neither is published (good), but any container on the project network can use Redis freely: read cached answers from every collection, delete or inflate rate-limit keys (see M1), poison cached answers served to others. The worker runs untrusted-file parsers (M2); the web container is internet-facing if the Caddy profile is used. The app's DB role is a superuser, so a compromise can read the whole database, drop the audit trigger (M4) or run programs in the Postgres container.
- **Impact:** Lateral movement from the most exposed container to all data; cache poisoning.
- **Fix:** `redis-server --requirepass` from `.env` and `REDIS_URL` with it; put Postgres and Redis on an `internal: true` network joined only by api and worker; create a non-superuser runtime role; add `--save "" --appendonly no` to Redis unless persistence is wanted.
- **Verify:** `docker compose exec web nc -z redis 6379` fails; `redis-cli ping` without the password returns `NOAUTH`.
- **Status:** **FIXED** by commit f20b1ca, "Harden the VM Compose stack and add a readiness check that tests the database and Redis". Redis requires `REDIS_PASSWORD` and keeps nothing on disk; Postgres and Redis are on an internal network joined only by api and worker (verified: the web container cannot resolve or reach them). Not done: a non-superuser runtime database role.

### D8. No container hardening, limits or log rotation
- **Where:** [docker-compose.yml:20-65](../../deploy/vm/docker-compose.yml#L20): no `mem_limit`/`cpus`/`pids_limit`, no `read_only`, `cap_drop`, `security_opt: no-new-privileges`, no `user:` for web/postgres/redis, no `logging:` options. Good: the API image runs as a non-root `app` user ([Dockerfile:22-23](../../Dockerfile#L22)).
- **Attack/Risk:** A runaway or hostile parse (up to 1 GB per file, [config.py:58](../../api/config.py#L58)) or a build can take the VM's memory; nothing stops the worker from starving other apps on the machine. nginx and Caddy keep default capabilities. Container logs grow without limit (default `json-file`).
- **Impact:** Noisy-neighbour outage on a shared host; disk filled by logs.
- **Fix:** Per-service limits; `cap_drop: [ALL]` plus `no-new-privileges` on api, worker, web; `read_only: true` with tmpfs where possible; `logging: {driver: json-file, options: {max-size: 10m, max-file: "3"}}`.
- **Verify:** `docker inspect` shows memory limits and cap drops; `docker stats` stays within bounds under a large upload.
- **Status:** **FIXED** by commit f20b1ca, "Harden the VM Compose stack and add a readiness check that tests the database and Redis". Every service drops all capabilities (adding back only what each image needs), sets `no-new-privileges`, `mem_limit`/`cpus` and `json-file` logs (10m x 5); api, worker, web, Postgres and Redis run read-only with tmpfs for scratch space. Verified by running the stack and ingesting a document. Not done: `pids_limit`, a `user:` for web, Postgres and Redis (their entrypoints need to start as root), read-only Caddy.

### D9. Images are built on the VM from floating tags
- **Where:** [retriv.sh:41](../../deploy/vm/retriv.sh#L41) (`up -d --build`, no `--pull`); [docker-compose.yml:14,54,63](../../deploy/vm/docker-compose.yml#L14) (`caddy:2`, `postgres:16`, `redis:7`); [Dockerfile:1,3](../../Dockerfile#L1) (`python:3.12-slim`, `apt-get upgrade`); [web/Dockerfile:1,8](../../web/Dockerfile#L1) (`node:22-alpine`, `nginx:1.27-alpine`); Trivy only scans CI's own build ([ci.yml:139-142](../../.github/workflows/ci.yml#L139)); fallback in [retriv.sh:59-61](../../deploy/vm/retriv.sh#L59)
- **Attack/Risk:** What runs on the VM is built there from whatever the registries, PyPI/npm (hash-locked), Hugging Face (M6) and Debian mirrors serve that day: not the image CI tested and scanned. `--build` without `--pull` also leaves old base layers in place indefinitely (see P6). A failed deploy rolls back by rebuilding the previous release from source, which needs all those services reachable during an outage and may not give the same image.
- **Impact:** Unreproducible deployments; scans do not describe the running software; slow and fragile rollback.
- **Fix:** Build once in CI, push to a registry by digest, have the VM only `docker compose pull`; pin images as `name@sha256:...` in Compose and Dockerfiles.
- **Verify:** `docker image inspect` on the VM shows the digest CI built and Trivy scanned.
- **Status:** OPEN. Largely addressed since the audited commit by 1f88883, "Deploy to the VM from container images built in CI ...": CI builds, scans and pushes the images and the VM pulls them by digest. Still open: base images and `postgres`, `redis` and `caddy` are not pinned by digest.

### D10. Secrets handling in the VM `.env`
- **Where:** [retriv.sh:37-40](../../deploy/vm/retriv.sh#L37) (copies `deploy/vm/.env` to `$ROOT/.env` only if the latter is absent, then symlinks it into each release); [web/e2e-deploy/deploy.spec.ts:57-92](../../web/e2e-deploy/deploy.spec.ts#L57) (edits `deploy/vm/.env`, creates it before `chmod 600`, `.env.new` the same); [docker-compose.yml:30,49](../../deploy/vm/docker-compose.yml#L30) (`env_file` gives api and worker every variable); [:58](../../deploy/vm/docker-compose.yml#L58) (Postgres password in container env)
- **Attack/Risk:** (1) After the first pipeline run there are two `.env` files. Rotating the Anthropic key or switching to a real model through Playwright updates `deploy/vm/.env`, which the pipeline no longer reads: the live stack keeps the old key or the stand-in model and nothing says so. (2) `cp` and `.env.new` are created with the default umask and fixed afterwards; the window is short but real on a multi-user VM. (3) Every secret is visible through `docker inspect` to anyone with Docker or sudo on the shared host. (4) `TOTP_ENCRYPTION_KEY` exists only in this file; losing it makes every two-step enrolment unrecoverable.
- **Impact:** Stale or leaked keys, silent configuration drift, unrecoverable two-step data.
- **Fix:** One `.env` at `$ROOT` that both paths use; `umask 077` first; store a sealed copy of the three generated secrets in Key Vault; later move to Docker secrets or Key Vault references.
- **Verify:** Rotate a test value through both paths and see it in `docker compose config`; `stat -c %a` shows 600 at every moment.
- **Status:** OPEN.

### D11. The "healthy" check is shallow
- **Where:** [api/routes/health.py:8-10](../../api/routes/health.py#L8) (returns ok without touching Postgres or Redis), [retriv.sh:24-35](../../deploy/vm/retriv.sh#L24) (waits for the `api` container only), [deploy-vm.yml:63-66](../../.github/workflows/deploy-vm.yml#L63) (curls the same endpoint)
- **Attack/Risk:** The API runs migrations before serving, so the database was reachable at start; Redis, the worker, the model key and the search index are never checked. A crash-looping worker or a rejected model key still ends in "deployed". The deep browser check exists (`playwright.remote.config.ts`) but only runs by hand.
- **Impact:** Broken ingestion or answers shipped with a green deploy.
- **Fix:** A readiness route that does `SELECT 1` and a Redis ping; `retriv.sh` also waits for the worker container; run `scripts/smoke.py` through the VM after deploy.
- **Verify:** Stop Redis, confirm readiness fails and the deploy rolls back.
- **Status:** **FIXED** by commit f20b1ca, "Harden the VM Compose stack and add a readiness check that tests the database and Redis". `GET /api/health/ready` checks the database and Redis; the api container health check, `retriv.sh` (which also requires the worker to stay running) and the deploy workflow's final check use it, and `/api/health` stays cheap. Not done: running `scripts/smoke.py` through the VM after a deploy.

### D12. The Azure path (never run) has broad rights and unattended bootstrap
- **Where:** [docs/azure.md:50-51](../../docs/azure.md#L50) (CI identity needs *Contributor* plus *User Access Administrator* on the resource group); [.github/workflows/deploy.yml:65-73](../../.github/workflows/deploy.yml#L65) (on the first push to `main`, creates all infrastructure with no what-if and no approval for staging); [infra/modules/postgres.bicep:30-33](../../infra/modules/postgres.bicep#L30) (firewall rule 0.0.0.0, "allow Azure services"; in [docs/security.md:34](../../docs/security.md#L34)); [infra/main.bicep:81](../../infra/main.bicep#L81) (the app connects as the admin login); [infra/modules/containerapps.bicep:85](../../infra/modules/containerapps.bicep#L85) (`allowInsecure: true` internal ingress); [deploy.yml:12-13](../../.github/workflows/deploy.yml#L12) also fires on every merge to `main`, next to `deploy-vm.yml`
- **Risk/Impact:** The CI identity can grant itself any role in the resource group; any merge to `main` provisions paid resources; any Azure-hosted service in any tenant can attempt to reach Postgres (only the password protects it); the DB admin credential is the runtime credential (M4). Until the variables are set, `deploy.yml` fails on every push to `main`, creating noise that can hide a real `deploy-vm` failure.
- **Fix:** Scope the role assignment to what the templates need or pre-create role assignments; require reviewers on `staging`; private endpoint for Postgres; separate runtime login; disable `deploy.yml` (`on: workflow_dispatch`) until Azure is chosen.
- **Verify:** `az deployment group what-if` in a PR job; `az postgres flexible-server firewall-rule list`.
- **Status:** OPEN (Postgres firewall: Documented).

## Low
### D13. Destructive Playwright path and sensitive file in build contexts
- **Where:** [web/e2e-deploy/deploy.spec.ts:29-38](../../web/e2e-deploy/deploy.spec.ts#L29) (`DEPLOY_ACTION=down`: `compose down -v` then `rm -rf ~/${FOLDER}`); [web/e2e-deploy/vm.ts:13](../../web/e2e-deploy/vm.ts#L13) (regex still allows names like `.ssh`); [deploy.spec.ts:117,119](../../web/e2e-deploy/deploy.spec.ts#L117) (generated admin password in `web/.deploy/`; admin email put inside a quoted remote shell string); [web/.dockerignore](../../web/.dockerignore) (`node_modules`, `dist` only) with [web/Dockerfile:5](../../web/Dockerfile#L5) (`COPY . .`)
- **Risk/Impact:** One environment variable deletes the database volume, the uploaded files and the `.env` (the only copy of the TOTP key) with no prompt and no backup. A local `docker build web` copies `web/.deploy/admin-password.txt` into the build stage layers (the final nginx image does not contain it). The password file itself is mode 600 and ignored by git (good).
- **Fix:** Require `DEPLOY_CONFIRM=<folder name>` for `down`; refuse a dump-less `down`; add `.deploy` to `web/.dockerignore` and the root `.dockerignore`; reject names starting with a dot.
- **Verify:** `docker build web` then `docker history`/`dive` shows no `.deploy` path.
- **Status:** OPEN.

### D14. The optional public profile (Caddy) is untested
- **Where:** [docker-compose.yml:12-19](../../deploy/vm/docker-compose.yml#L12), [Caddyfile:1-8](../../deploy/vm/Caddyfile#L1), [nginx.conf:14](../../web/nginx.conf#L14) (`X-Forwarded-Proto $scheme`, always `http`)
- **Risk/Impact:** Never run (Unverified). It would publish 80 and 443 on all interfaces (Docker bypasses host firewall rules), with no edge rate limit and no security headers from Caddy (nginx and the API add theirs). Because nginx always tells the API the scheme is `http`, any redirect the API builds would point to `http://`; HSTS softens this. The certificate and its account live in `caddy_data` with no backup (renewal needs ports 80/443 owned by Retriv, which the docs say may belong to another app). The hostname depends on the VM's public IP (P12).
- **Fix:** Pass `X-Forwarded-Proto` from Caddy through nginx (`$http_x_forwarded_proto`); agree the ports first; add Caddy rate limiting and pin `caddy@sha256`.
- **Verify:** Request the public name over HTTPS and check redirects and headers.
- **Status:** OPEN.

## Already handled (verified in code; see [docs/security.md](../../docs/security.md))

- Only the web app is published, bound to `127.0.0.1:${WEB_PORT}` ([docker-compose.yml:24](../../deploy/vm/docker-compose.yml#L24)); API, Postgres and Redis publish nothing; ports 80/443 only exist under the opt-in `public` profile; own Compose project name; `--remove-orphans` is project-scoped.
- Production start-up refuses `COOKIE_SECURE=false`, missing `ALLOWED_HOSTS`, missing DB/Redis URLs ([api/config.py:119-128](../../api/config.py#L119)); the VM `.env` template sets production mode, a host allowlist and tighter limits (`QUESTIONS_PER_MINUTE=10`, `QUESTIONS_PER_DAY=200`, [deploy/vm/.env.example](../../deploy/vm/.env.example)). Interactive API docs are off in production.
- Secrets are generated per VM with `openssl rand` (never defaults), `.env` ends at mode 600, excluded from the code copy by both paths ([deploy-vm.yml:59](../../.github/workflows/deploy-vm.yml#L59), [vm.ts:64-67](../../web/e2e-deploy/vm.ts#L64)); the Anthropic key is handed over on stdin and the temp file removed ([deploy.spec.ts:73-84](../../web/e2e-deploy/deploy.spec.ts#L73)).
- `deploy-vm.yml`: OIDC with no stored cloud secret, `id-token: write` plus `contents: read` only, one concurrent run, GitHub context values passed through `env:` rather than inline in `run:`, SHA shortened with shell parameter expansion. `retriv.sh`: `flock` against concurrent runs, health-gated switch with automatic return to the previous release, last five releases kept.
- CI must pass in full, including the eval gate, before the Azure deploy proceeds ([deploy.yml:27-48](../../.github/workflows/deploy.yml#L27)); production deploys only digests staging already ran.
- The API image runs as a non-root user; the embedding model is baked in so the running container does not download anything ([Dockerfile:6-15,22-23](../../Dockerfile#L6)).
