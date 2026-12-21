# Runbook

For whoever is on call. The live deployment is the Docker Compose stack on the VM ([deployment.md](deployment.md));
this page is what to do when something needs doing or goes wrong. Sections and table rows marked *Container Apps
design* describe the template in [azure.md](azure.md), which is kept as a reference and not deployed.

Never put question, answer or document text into a ticket, a chat or a log line when investigating. The app never
logs it, and the traces carry only counts, durations, model names and error types.

## Deploy

The live deployment is the `production` environment on the VM, described in [deployment.md](deployment.md).

- A change that merges to `main` and passes CI (including the evals job) is built into images, scanned, and deployed
  by the `deploy-vm` workflow once the `production` environment approves it (if a required reviewer is set).
- A deployment that fails its health check leaves the previous release running: `retriv.sh` starts it again.
- Database changes are **forward-only and additive**: a new release must work with the previous release's
  code, so a rollback never needs a database rollback. A change that removes or renames something is done in
  two releases (add the new, ship, then remove the old).

## Roll back

Actions, **rollback-vm**, Run workflow (on `main`), give a reason and leave the version empty; or on the VM
`retriv.sh rollback`. It starts the previous release's images again (they are still on the machine), so nothing is
pulled or rebuilt. If there is no earlier release it stops and changes nothing. To go back further, give a published
version (`vX.Y.Z`) whose folder is still on the VM; the last five are kept.

Rolling back does not undo data: documents uploaded and answers given during the bad release stay. Restoring data
is a separate step (below and `retriv.sh restore`).

## Restore

| What is lost | How to get it back |
| --- | --- |
| A document someone removed | It is kept 30 days. Open the document page and restore a version. Past 30 days it is purged from the database; the file store keeps a soft-deleted copy for a further 30 days (`az storage blob undelete`). |
| An old version of a document | Document page, **Versions**, **Restore**. It becomes a new version. |
| The search index (damaged, deleted, or a new empty index after a size change) | It is derived data. Run `az containerapp exec -g <rg> -n retriv-<env>-api --command "python -m api.reindex"`. Every current document is queued again; each keeps answering from its old passages until the new ones are ready (with a brand-new empty index, questions answer "being rebuilt" until documents finish). Watch progress on the Documents page. |
| The database | Postgres keeps point-in-time backups for 14 days. Restore to a new server: `az postgres flexible-server restore -g <rg> -n <new-name> --source-server <old> --restore-time <UTC time>`. Then set the Key Vault secret `database-url` to the new server and restart the API and worker revisions. Check the app, then retire the old server. Sign-in sessions and the answer cache are not affected (cache is rebuilt as questions come in). |
| A file store | Restore the container from soft delete (`az storage blob undelete` per blob, or the portal's undelete). If files are truly gone, the documents still exist but processing them again fails with a plain message; ask the editor to upload them again. |
| A leaked secret (*Container Apps design*) | See "Keys, sessions and incidents on the VM" below for what each key really does. In Key Vault: `az keyvault secret set`, then `az containerapp revision restart`. |

### Restore on the shared VM (Docker Compose deployment)

Backups are made by `retriv.sh` on the VM, not by Azure: see "Backups and restore" in [deployment.md](deployment.md).

1. List what there is: `ls -l ~/<folder>/backups`. A backup is a pair, `retriv-<time>.dump` (database) and
   `retriv-<time>.appdata.tar` (uploaded files and search index). Pick the newest one from before the problem.
2. `~/<folder>/retriv.sh restore retriv-<time> --yes`. It stops the API and worker, replaces the database and the
   files together, starts them and waits for health. Everything saved after the backup is gone. The one-off `migrate`
   step runs again as the API starts, which puts the limited database login's permissions back.
3. Run the smoke test through the tunnel (`python scripts/smoke.py http://localhost:<port>`), sign in and open a document.
4. A deploy takes a backup before it starts; a daily one is a crontab line:
   `15 2 * * * /home/<user>/<folder>/retriv.sh backup >> /home/<user>/<folder>/state/backup.log 2>&1`.
   Backups on the VM's own disk do not protect against losing the VM: copy them elsewhere.

After any restore, run the smoke test: `python scripts/smoke.py https://<web address>`.

## Keys, sessions and incidents on the VM

What each secret in the VM's `.env` does, and what rotating it really changes:

| Secret | What it protects | Rotating it |
| --- | --- | --- |
| `SECRET_KEY` | Signs the CSRF token that browsers send with every change | Open pages get a 403 on their next change until reloaded. It does **not** sign anyone out: sessions are random tokens in the database. To end sessions use the command below. |
| `TOTP_ENCRYPTION_KEY` | Encrypts each person's two-step-code secret in the database | Put the new key **first**, separated by a comma from the old: `TOTP_ENCRYPTION_KEY=<new>,<old>`. Restart, run `python -m api.users reencrypt-totp`, then remove the old key. Nobody has to re-enrol. If the only key is lost, every two-step secret is unreadable and must be re-enrolled. |
| `POSTGRES_PASSWORD` | The database owner, used only by the one-off migrate step and by `retriv.sh` for backups | Change it in Postgres (`ALTER ROLE retriv PASSWORD ...`) and in `.env`, then redeploy. |
| `RUNTIME_DB_PASSWORD` | The limited login the API and worker use | Change it in `.env` and redeploy: the migrate step sets the new password on the role before the API starts. |
| `REDIS_PASSWORD` | The cache and rate-limit store | Change it in `.env` and redeploy (the cache starts empty). |
| `ANTHROPIC_API_KEY` and other model keys | Spend at the vendor | Revoke the old one at the vendor first, put the new one in `.env`, redeploy. |

All of them live in one file, `~/<folder>/.env` (mode 600). After editing it, `~/<folder>/retriv.sh deploy` on the
current release, or run the **deploy-vm** workflow, recreates the containers with the new values.

**Suspected compromise of an account or a session:**

1. Sign everyone out: `docker compose -p <project> exec api python -m api.users end-all-sessions` (run it from
   `~/<folder>/deploy/vm`, with `sudo`). Everyone signs in again.
2. Reset the person's password from the Users page (it also ends their sessions), or disable the account.
3. Read the audit page, or export it: `... exec -T api python -m api.users export-audit --since <date> > audit.jsonl`.
4. If a model key might be exposed, revoke it at the vendor before anything else.

**An admin is locked out** (five wrong passwords lock an account for 15 minutes, and anyone who knows the email can
cause that): wait, or clear it with `... exec api python -m api.users unlock --email <address>`. With no admin left
at all, create one: `... exec api python -m api.users create-admin --email ... --name ...`.

**Keeping the audit log.** It cannot be edited or pruned from the app, and it lives in the database. Copy it off the
machine on a schedule with `export-audit --since <last copy>`.

**Freeing disk.** Each release that is built or pulled leaves older images behind: `~/<folder>/retriv.sh prune`
removes this project's unused ones (it never touches other apps' images or the shared build cache).

## Alerts and what to do (Container Apps design)

These alerts exist in the unused Azure template, not on the VM. On the VM, set `OTEL_EXPORTER_OTLP_ENDPOINT` and create the metric alerts below in your telemetry backend; until then nothing alerts, so look at `retriv.sh status` and the Documents page. Alerts from the template email the address set as `ALERT_EMAIL` when the infrastructure is deployed. All of them look at the last
15 minutes.

| Alert | What it means | First steps |
| --- | --- | --- |
| **api-5xx** (severity 1) | The API is answering with server errors | Check the latest deploy (roll back if it started then). Look at the `errors` metric by code and the API logs by request id. Common causes: database or Redis unreachable, a model provider down (answers fail with `answer_unavailable`; the fallback model should take over if configured). |
| **api-restarts** (1) | The API container keeps crashing | `az containerapp logs show -n retriv-<env>-api -g <rg> --follow`. A missing Key Vault secret or a bad setting stops startup with a plain message. Roll back if it began with a deploy. |
| **worker-restarts** (2) | Documents will not process | Same for the worker. Documents wait in the queue; nothing is lost. |
| **queue-backlog** (2) | Wake-up messages are piling up | The worker is down, stuck or slower than the uploads. Check the worker logs and the Documents page for failing files. The worker scales up to its limit on queue length; raise it if this is just volume. |
| **postgres-cpu** (2) | Database CPU is high | Check for a heavy admin page (Usage over a very long range) or a re-index storm; scale the server SKU up if it is steady load. |
| **postgres-storage** (1) | Disk is almost full | Increase storage (`az postgres flexible-server update --storage-size`). Usage events and audit rows are the biggest tables. |
| **redis-memory** (3) | Cache is nearly full | The answer cache evicts old entries; raise the size or shorten the cache lifetime in Settings. |

Alerts on the OTLP backend (traces and metrics sent from the app). Create these in SigNoz or whichever
backend is used:

| Metric | Alert when | Likely cause |
| --- | --- | --- |
| `retriv.time_to_first_token` p95 | above 2.5 s for 15 minutes | Slow model or search; check the `generate` and `search` spans |
| `retriv.fallbacks` rate | above 10% of answers | The main model is slow or failing (a fallback model is answering) |
| `retriv.abstentions` rate | doubles against last week | Documents missing, a bad index, or a settings change to the relevance threshold |
| `retriv.ingestion_failures` | above 3 in an hour | A bad batch of files, or the OCR service is down |
| `retriv.cost_usd` | above the daily budget you set | A loop or a very popular collection; see the Usage page. A collection's monthly budget stops new questions on its own |
| `retriv.errors` code `rate_limited` or `budget_reached` | sudden rise | One user hammering the API, or a budget was reached early in the month |

## Routine tasks

- **Add the first admin:** `create-admin` (see [deployment.md](deployment.md)). **A locked-out admin:** `unlock` (above), or
  another admin resets the password from the Users page.
- **Turn on two-step codes for admins:** once admins have enrolled (Account page), set `REQUIRE_ADMIN_TOTP=true` in
  `.env` and redeploy. Until they enrol, the admin pages answer "turn on two-step codes".
- **Set real prices and spend limits:** `MODEL_PRICES_JSON`, `DAILY_SPEND_LIMIT_USD` and `NEW_COLLECTION_BUDGET_USD` in
  `.env`, and a monthly limit at the model vendor.
- **Rotate the database password:** see the table in "Keys, sessions and incidents on the VM".
- **Change the answer or embedding model:** Settings. Changing the embedding model or size asks for
  confirmation, shows the estimated cost and time, and processes every document again.
- **Load test before a big release:**
  `python scripts/loadtest.py --base https://<staging web address> --admin-email <admin> --rate 4 --duration 900`.
  It creates and then disables throwaway users. The target is 4 answers a second for 15 minutes with the 95th
  percentile of the time to the first word under 2.5 seconds, against real models.

## Who to ask

Keep this table current: who owns the Azure subscription, who can approve `production`, who holds the model
vendor accounts, and where the OTLP backend lives. It is deliberately empty here so it is not out of date the day
it is written.

| Role | Person |
| --- | --- |
| Azure subscription owner | |
| Approves production deployments | |
| Model vendor accounts | |
| Telemetry backend | |
