# Retriv

Intelligent Knowledge Retrieval Powered by Hybrid RAG.

A production-oriented knowledge base that combines BM25 keyword search, vector retrieval, reranking, and RAG to deliver context-aware answers.

Choices made along the way are in `docs/decisions.md`; what broke and how it was fixed is in `STATUSLOG.md`.

## Status

Milestone 1 of 11 (skeleton): layout, Docker Compose, Postgres models and migrations, health route, CI.

## Run

```bash
cp .env.example .env
docker compose up --build
```

- API: http://localhost:8000/api/health (docs at `/api/docs` outside production)
- Web: http://localhost:5173
- The `api` container applies migrations on start.

## Test

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python --require-hashes -r requirements.txt -r requirements-dev.txt
createdb retriv_test   # any empty Postgres 16 database
export TEST_DATABASE_URL=postgresql+psycopg://<user>@localhost:5432/retriv_test
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/mypy api db core worker

cd web && npm ci && npm run lint && npm test
```

Without `TEST_DATABASE_URL` the migration tests are skipped.

## Configure

All settings come from environment variables (see `.env.example`). Never commit `.env`.
In production (`APP_ENV=production`) the app refuses to start if `DEV_LOGIN` is on or `DATABASE_URL` / `REDIS_URL` are unset.

## Dependencies

Python requirements are hash-locked. After editing `requirements.in` or `requirements-dev.in`:

```bash
uv pip compile requirements.in --generate-hashes -o requirements.txt --python-version 3.12
uv pip compile requirements-dev.in --generate-hashes -o requirements-dev.txt --python-version 3.12
```
