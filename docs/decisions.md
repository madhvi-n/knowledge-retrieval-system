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
