# Milestones

Where each part of Retriv stands. The README links here so it can stay about what the project is and how to run it.

| # | Milestone | Status |
| --- | --- | --- |
| 1 | Skeleton: repository layout, Docker Compose, Postgres models and migrations, health route, CI | ✅ Done |
| 2 | Retrieval core: chunking, local FAISS + BM25 + RRF backend, rerank, answers with citations, CLI | ✅ Done |
| 3 | Auth and permissions: login, sessions, two-step codes, users and teams, roles, collections and access | ✅ Done |
| 4 | Ingestion: uploads, file store, job queue, worker, parsers for all types, OCR, versioning | ✅ Done |
| 5 | Ask API: NDJSON stream, conversations, permission-safe cache, fallback provider, abstention | ✅ Done |
| 6 | UI part 1: shell, sidebar, Ask page, Sources panel, conversation list, composer, feedback | ✅ Done |
| 7 | UI part 2: Documents, document detail, Settings with history and estimate | ✅ Done |
| 8 | Evals harness, golden-set format, thresholds, CI gate | ✅ Done |
| 9 | Admin pages: Users, Collections, Quality, Usage, Audit; usage events and cost | ✅ Done |
| 10 | Azure: search backend, Blob, Service Bus, Key Vault, telemetry, infrastructure as code, deploy and rollback workflows | ✅ Done as the VM deployment: the `production` environment on the shared Azure VM (Docker Compose; images built and scanned in CI and pulled by digest; one-command rollback). The Container Apps templates (`infra/`) are kept as a design reference and will not be deployed (no write access to the subscription). The automated GitHub deploy reaches the VM once a subscription admin assigns its one role (see [deployment.md](deployment.md)) |
| 11 | Hardening: security suite, load test script, runbook, written security audit | 🟨 Mostly done: the audited findings are fixed or mitigated except those needing people or infrastructure, listed in [security/](security/) and [security.md](security.md). Not built: the accessibility audit and the budget field on the Collections page; the load test has not been run against real models (see [runbook.md](runbook.md)) |

Details: [azure.md](azure.md) (the Azure design and what has been verified), [deployment.md](deployment.md) (the VM that is actually deployed to), [runbook.md](runbook.md), and the written audits in [security/](security/).
