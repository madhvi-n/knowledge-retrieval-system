# Decisions

Choices made where the spec was ambiguous. Newest last.

- **M1: models use portable SQLAlchemy types** (`Uuid`, `JSON`) so the same models work on Postgres and in unit tests. Postgres is still the only supported database.
- **M1: `audit_log` is insert-only at the database level** with a trigger that rejects UPDATE and DELETE, not just by convention.
- **M1: IDs are UUIDs** for every table except `sessions` (SHA-256 hex of the cookie value) and `password_resets` (token hash).
- **M1: web scaffold is deliberately tiny** (React 19 + Vite + TypeScript) so the Compose `web` service and CI have something to build; the real UI starts in milestone 6.
- **M1: pip-audit runs in CI only**; it needs network and isn't part of the local test run.
