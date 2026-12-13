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
| **Per-user rate limits**: 20 questions a minute, 6 uploads or settings changes a minute, a daily cap | `QUESTIONS_PER_MINUTE`, `QUESTIONS_PER_DAY`, `CHANGES_PER_MINUTE` (0 turns one off); `api/guards.py::limit`, Redis in production. Answers 429 with `Retry-After` | `test_hardening.py` (per-user buckets, window reset, daily cap, shared uploads and settings allowance) |
| **Lockout**: 5 failed sign-ins lock an account for 15 minutes; per-address login limit | `api/routes/auth.py`, `api/security.py` | `tests/api/test_login_sessions.py` |
| **Per-collection monthly cost budget** blocks new questions when reached | Collections have `monthly_budget_usd`; `api/budget.py` sums this month's usage events; `/ask` answers 429 `budget_reached` | `test_hardening.py` (blocked at the budget, raised and cleared, last month ignored, cost split across collections, narrowing the scope) |
| **Session expiry** | Idle and absolute limits in `api/security.py` | `tests/api/test_login_sessions.py` |
| **Uploads**: type by content, size and page caps, sanitised names, generated storage keys | `core/parsing/detect.py`, `api/routes/documents.py`, `core/files.py` | `tests/unit/test_detect.py`, `tests/api/test_documents.py`, `tests/unit/test_azure_blob_store.py` (keys that could climb out are refused by every store) |
| **Parsing in a sandbox**: subprocess, no network, time and memory limits | `core/parsing/sandbox.py`, `runner.py` | `tests/unit/test_readers.py`, `tests/api/test_ingestion_worker.py` |
| **Prompt injection**: passages fenced as data, rule fixed after the editable prompt, no images, raw HTML or external links in answers | `core/answer.py` (`UNTRUSTED_RULE`, fences); `web/src/pages/ask/Answer.tsx` (`skipHtml`, no `img`, links stripped) | `tests/unit/test_ask_core.py`, `tests/api/test_ask.py`, `web/src/pages/ask/components.test.tsx`; the eval set has injection fixtures (`evals/golden.jsonl`) |
| **No pickle anywhere** | JSON and `.npy` (loaded without pickle) for the local index | `tests/unit/test_security_static.py` (no pickle-family imports, no `allow_pickle=True`); `tests/contract/test_search_backend.py` |
| **Parameterised SQL only** | SQLAlchemy constructs and bound `text()` parameters | `test_security_static.py` (no formatted SQL anywhere in the source) |
| **Secrets from the environment or Key Vault; gitleaks** | `api/config.py` holds no secret defaults; Container Apps read Key Vault references | `test_security_static.py`; gitleaks runs over the whole history in CI |
| **Question and answer text never in logs, traces or analytics** | Log calls name error types and counts; `core/telemetry.py` drops attribute names that could carry text | `test_security_static.py::test_the_code_that_handles_text_never_logs_it`; `tests/unit/test_telemetry.py`; `tests/api/test_telemetry_wiring.py` (searches every span for the question and answer) |
| **Audit log** is insert-only and covers sign-ins, uploads, replacements, removals, access, settings | A database trigger blocks update and delete; `api/audit.py` | `tests/api/test_admin.py`, `tests/api/test_documents.py`; `tests/integration/test_migrations.py` |
| **Permissions**: nobody sees another collection's passage, document, conversation, cached answer or count | `api/permissions.py` filter applied before ranking | `tests/api/test_permission_leaks.py`, `tests/api/test_ingestion_leaks.py`, `tests/contract/test_search_backend.py`, the eval gate's `permission_leaks` = 0 |
| **Dependencies hash-locked; pip-audit and npm audit; Dependabot weekly** | `requirements*.txt` with hashes, `package-lock.json`, `.github/dependabot.yml` | CI (`backend` and `web` jobs); Trivy scans the image |

## Known gaps and trade-offs

- **Azure AI Search keyword statistics** are computed over the whole index, not only the collections a person can
  read (see [azure.md](azure.md)). Text is never returned across collections, but scores can be nudged.
- **The CSP allows inline styles** (`style-src 'unsafe-inline'`) because the interface sets a few `style`
  attributes. Scripts are never inline. Removing the attributes would allow a stricter style policy.
- **The Postgres firewall rule allows Azure services.** Move it to a private network before holding real data.
- **Rate limits fail open** if Redis is unreachable (the limiter logs a warning); sign-in lockout still applies
  because it is kept in Postgres.
- **A written security audit lists further open findings**, by phase and with fixes and status:
  [before deployment](security/audit-pre-deployment.md), [during deployment](security/audit-during-deployment.md) and
  [after deployment](security/audit-post-deployment.md). Each finding's Status says whether it is still open.
- **Not independently audited.** These are the project's own tests, not a penetration test.
