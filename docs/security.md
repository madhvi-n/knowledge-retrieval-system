# Security requirements: where each one is enforced and tested

One row per requirement in the build spec. "Test" names the file that fails when the behaviour regresses. Run
them all with `pytest` (they need the test database, see the README) and `cd web && npm run e2e`.

| Requirement | Where it is enforced | Test |
| --- | --- | --- |
| **Headers.** Content-Security-Policy, `nosniff`, `Referrer-Policy: no-referrer`, `frame-ancestors 'none'`, HSTS in production | API: `api/guards.py` (`SecurityHeadersMiddleware`, outermost so refusals carry them too). Web: `web/nginx.conf` (a policy that allows only the app's own scripts, no inline scripts) | `tests/api/test_hardening.py` (headers on every kind of response, HSTS in production only); `web/e2e/cookies.spec.ts` and `web/e2e-remote/deployed.spec.ts` (no browser complaints while using the real app) |
| **Host allowlist** | `ALLOWED_HOSTS`; `HostAllowlistMiddleware`. Required in production (the app will not start without it). `/api/health` is exempt because the platform probes by container address | `test_hardening.py` (matching rules, refusal, health exemption, production start-up) |
| **Origin and Sec-Fetch-Site checks** on state-changing requests | `OriginCheckMiddleware` in `api/deps.py`; CSRF token on every unsafe request | `tests/api/test_csrf_origin.py` |
| **CORS closed** | No CORS middleware is installed; nothing sets `Access-Control-*` | `test_hardening.py::test_cors_is_closed` |
| **API docs off in production** | `create_app` | `test_hardening.py::test_the_interactive_docs_exist_in_development_and_not_in_production` |
| **Per-user rate limits**: 20 questions a minute, 6 uploads or settings changes a minute, a daily cap | `QUESTIONS_PER_MINUTE`, `QUESTIONS_PER_DAY`, `CHANGES_PER_MINUTE` (0 turns one off); `api/guards.py::limit`, Redis in production, and an in-process limiter takes over if Redis is unreachable. Answers 429 with `Retry-After` | `test_hardening.py` (per-user buckets, window reset, daily cap, shared uploads and settings allowance); `tests/unit/test_ratelimit.py` (still limits when Redis is down) |
| **Lockout**: 5 failed sign-ins lock an account for 15 minutes; per-address login limit; an operator can unlock at once | `api/routes/auth.py`, `api/security.py`; `python -m api.users unlock` | `tests/api/test_login_sessions.py`, `tests/api/test_break_glass.py` |
| **Spend ceilings**: a monthly budget per collection, a daily ceiling for everyone, a default budget for new collections; a model with no price is billed at the highest price, not zero | `monthly_budget_usd`, `DAILY_SPEND_LIMIT_USD`, `NEW_COLLECTION_BUDGET_USD`; `api/budget.py`; `core/pricing.py`; `/ask` answers 429 `budget_reached` or `daily_limit_reached` | `test_hardening.py` (blocked at the budget, raised and cleared, last month ignored, cost split across collections, the daily ceiling, default budget); `tests/unit/test_pricing.py` |
| **Session expiry** | Idle and absolute limits in `api/security.py` | `tests/api/test_login_sessions.py` |
| **Uploads**: type by content, size and page caps, sanitised names, generated storage keys | `core/parsing/detect.py`, `api/routes/documents.py`, `core/files.py` | `tests/unit/test_detect.py`, `tests/api/test_documents.py`, `tests/unit/test_azure_blob_store.py` (keys that could climb out are refused by every store) |
| **Parsing in a sandbox**: subprocess, no network, time and memory limits | `core/parsing/sandbox.py`, `runner.py` | `tests/unit/test_readers.py`, `tests/api/test_ingestion_worker.py` |
| **Prompt injection**: passages fenced as data, rule fixed after the editable prompt, no images, raw HTML or external links in answers | `rag/answer.py` (`UNTRUSTED_RULE`, fences); `web/src/pages/ask/Answer.tsx` (`skipHtml`, no `img`, links stripped) | `tests/unit/test_ask_core.py`, `tests/api/test_ask.py`, `web/src/pages/ask/components.test.tsx`; the eval set has injection fixtures (`evals/golden.jsonl`) |
| **No pickle anywhere** | JSON and `.npy` (loaded without pickle) for the local index | `tests/unit/test_security_static.py` (no pickle-family imports, no `allow_pickle=True`); `tests/contract/test_search_backend.py` |
| **Parameterised SQL only** | SQLAlchemy constructs and bound `text()` parameters | `test_security_static.py` (no formatted SQL anywhere in the source) |
| **Secrets from the environment; gitleaks** | `api/config.py` holds no secret defaults; on the VM they live in a mode-600 `.env`, and the database owner's password is kept out of the API and worker | `test_security_static.py`, `tests/unit/test_deploy_config.py`; gitleaks runs over the whole history in CI and, once installed, as a pre-commit hook |
| **Question and answer text never in logs, traces or analytics** | Log calls name error types and counts; `core/telemetry.py` drops attribute names that could carry text | `test_security_static.py::test_the_code_that_handles_text_never_logs_it`; `tests/unit/test_telemetry.py`; `tests/api/test_telemetry_wiring.py` (searches every span for the question and answer) |
| **Audit log** is insert-only, even against the app itself, and covers sign-ins, uploads, replacements, removals, access, settings. Typed emails of unknown accounts are never stored | Triggers block update, delete and truncate; the API and worker connect as `retriv_app`, which cannot change or erase it or drop the triggers (`db/roles.py`); the owner's credentials are held only by the one-off migrate step; `api/audit.py` | `tests/integration/test_audit_role.py` (against real Postgres), `tests/api/test_break_glass.py`, `tests/api/test_admin.py`, `tests/integration/test_migrations.py` |
| **Permissions**: nobody sees another collection's passage, document, conversation, cached answer or count | `api/permissions.py` filter applied before ranking | `tests/api/test_permission_leaks.py`, `tests/api/test_ingestion_leaks.py`, `tests/contract/test_search_backend.py`, the eval gate's `permission_leaks` = 0 |
| **Dependencies and images pinned and scanned**: hash-locked requirements, base images by digest, the embedding model by checksum, actions by commit; pip-audit, npm audit and Trivy weekly as well as on every push; Dependabot weekly | `requirements*.txt`, `package-lock.json`, the Dockerfiles and Compose files, `models.lock.json` and `scripts/verify_model.py`, `.github/workflows/`, `.github/dependabot.yml` | CI (`backend`, `web` and `secrets-and-images` jobs); `security-weekly.yml`; `tests/unit/test_deploy_config.py`, `tests/unit/test_verify_model.py`; `zizmor` and `actionlint` clean |

## Single-VM deployment

The live deployment is one Docker Compose stack on a shared Azure VM ([deployment.md](deployment.md)). What that
means for security, as built:

- **Networks.** Only the web container is published, on the VM's loopback address, reached through an SSH tunnel.
  The API and Postgres/Redis sit on internal networks with no route out; the worker has Postgres and the way out to
  model vendors, but no route to Redis; the web container cannot see the data stores.
- **Two database logins.** A one-off `migrate` service uses the owner's password to apply migrations and to create the
  limited `retriv_app` login. The API and worker use only that one, so a compromised app container cannot erase the
  audit log, drop its triggers or change the schema, and never holds the owner's password.
- **Containers.** Every container drops all capabilities, cannot gain privileges, has memory and CPU limits and rotated
  logs, and runs with a read-only root file system where the image allows it.
- **Secrets.** One `.env` in the deployment folder (mode 600, generated on the VM, never through GitHub). The keys for
  two-step codes and the database exist only there: keep a sealed copy elsewhere.
- **Images.** Built and scanned in CI, pushed to the GitHub registry and pulled by digest; base images are pinned by
  digest. The `production` GitHub environment only accepts deployments from `main`.
- **Data.** Two Docker volumes on the VM's own disk, backed up by `retriv.sh backup` (also before every deploy).
- **Where documents go.** See [data-handling.md](data-handling.md): with a vendor key set, questions and the passages
  found for them are sent to that vendor.

## Known gaps and trade-offs

Each item below is still true. The full list with reasons and fixes is in the three audits under
[security/](security/); a finding that needs a person or infrastructure rather than code is marked as such there.

- **Backups stay on the VM's disk.** Copy them elsewhere, rehearse a restore and set up an alert on a stale backup
  (P1). Nothing in the repository does these.
- **Parsing is isolated by an unprivileged user, dropped capabilities, limits and an in-process network block, not by
  a kernel-level network namespace** (M2). A memory-safety bug in a native parser is the residual risk. The worker can
  still reach Postgres and the outside world.
- **A lockout can be provoked by anyone who knows an email** (M5). The lock is audited and an operator can clear it
  with `python -m api.users unlock`.
- **Admin two-step codes are opt-in** (`REQUIRE_ADMIN_TOTP`, P7); there is a single admin unless you add another.
- **No monitoring service is wired in** (P5): no alert if the worker crash-loops or Redis stops. Set
  `OTEL_EXPORTER_OTLP_ENDPOINT` and create the alerts in the runbook.
- **No per-collection "do not send to a vendor" switch** (P10), and vendor terms are not recorded.
- **The built-in prices are placeholders** until real ones are put in `MODEL_PRICES_JSON` (P3), and the app's
  spend figures are estimates: set a limit at the vendor too.
- **The stand-in model is allowed in production** and shown with a notice (P4).
- **The CSP allows inline styles** (`style-src 'unsafe-inline'`) because the interface sets a few `style`
  attributes. Scripts are never inline.
- **Azure AI Search keyword statistics** are computed over the whole index (see [azure.md](azure.md)); only relevant if
  the Azure design is ever adopted.
- **Not independently audited.** These are the project's own tests, not a penetration test.
