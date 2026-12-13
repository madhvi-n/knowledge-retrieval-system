# Runbook

For whoever is on call. Setup is in [azure.md](azure.md); this page is what to do when something needs doing or
goes wrong. Resource names follow `retriv-<staging|prod>-<piece>`; the apps are `-api`, `-worker` and `-web`.

Never put question, answer or document text into a ticket, a chat or a log line when investigating. The app never
logs it, and the traces carry only counts, durations, model names and error types.

## Deploy

- **Staging** deploys by itself when a change merges to `main` and CI (including the evals job) is green.
- **Production:** make sure the commit is already on staging and looks right, then push a tag:
  `git tag v1.2.3 <commit> && git push origin v1.2.3`. A reviewer approves the `production` environment in
  the Actions run. The pipeline deploys the exact image digests staging ran and smoke-tests the site.
- A deployment that fails its smoke test leaves the previous revision serving (new revisions only get traffic
  once healthy). Read the failed step, fix forward, or roll back (below).
- Database changes are **forward-only and additive**: a new release must work with the previous release's
  code, so a rollback never needs a database rollback. A change that removes or renames something is done in
  two releases (add the new, ship, then remove the old).

## Roll back

Actions, **rollback**, choose the environment, Run. It moves API and web traffic to the previous revision and
switches the worker back, then checks the site. It takes under a minute and rebuilds nothing. If there is no
earlier revision it stops and changes nothing.

Rolling back does not undo data: documents uploaded and answers given during the bad release stay.

## Restore

| What is lost | How to get it back |
| --- | --- |
| A document someone removed | It is kept 30 days. Open the document page and restore a version. Past 30 days it is purged from the database; the file store keeps a soft-deleted copy for a further 30 days (`az storage blob undelete`). |
| An old version of a document | Document page, **Versions**, **Restore**. It becomes a new version. |
| The search index (damaged, deleted, or a new empty index after a size change) | It is derived data. Run `az containerapp exec -g <rg> -n retriv-<env>-api --command "python -m api.reindex"`. Every current document is queued again; each keeps answering from its old passages until the new ones are ready (with a brand-new empty index, questions answer "being rebuilt" until documents finish). Watch progress on the Documents page. |
| The database | Postgres keeps point-in-time backups for 14 days. Restore to a new server: `az postgres flexible-server restore -g <rg> -n <new-name> --source-server <old> --restore-time <UTC time>`. Then set the Key Vault secret `database-url` to the new server and restart the API and worker revisions. Check the app, then retire the old server. Sign-in sessions and the answer cache are not affected (cache is rebuilt as questions come in). |
| A file store | Restore the container from soft delete (`az storage blob undelete` per blob, or the portal's undelete). If files are truly gone, the documents still exist but processing them again fails with a plain message; ask the editor to upload them again. |
| A leaked secret | Rotate it in Key Vault (`az keyvault secret set`), then create a new revision (`az containerapp revision restart`). For `secret-key`, everyone is signed out; for `totp-encryption-key`, two-step codes stop working and must be re-enrolled, so rotate it only when you must. For a model key, also revoke it at the vendor. |

### Restore on the shared VM (Docker Compose deployment)

Backups are made by `retriv.sh` on the VM, not by Azure: see "Backups and restore" in [vm-deploy.md](vm-deploy.md).

1. List what there is: `ls -l ~/<folder>/backups`. A backup is a pair, `retriv-<time>.dump` (database) and
   `retriv-<time>.appdata.tar` (uploaded files and search index). Pick the newest one from before the problem.
2. `~/<folder>/retriv.sh restore retriv-<time> --yes`. It stops the API and worker, replaces the database and the
   files together, starts them and waits for health. Everything saved after the backup is gone.
3. Run the smoke test through the tunnel (`python scripts/smoke.py http://localhost:<port>`), sign in and open a document.
4. A deploy takes a backup before it starts; a daily one is a crontab line:
   `15 2 * * * /home/<user>/<folder>/retriv.sh backup >> /home/<user>/<folder>/state/backup.log 2>&1`.
   Backups on the VM's own disk do not protect against losing the VM: copy them elsewhere.

After any restore, run the smoke test: `python scripts/smoke.py https://<web address>`.

## Alerts and what to do

Alerts email the address set as `ALERT_EMAIL` when the infrastructure is deployed. All of them look at the last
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

- **Add the first admin:** see [azure.md](azure.md), step 6. **Reset a locked-out admin:** another admin resets the
  password from the Users page; with no other admin, create one the same way as the first.
- **Rotate the database password:** set it in Postgres, update the Key Vault secret `database-url`, restart the
  API and worker revisions, then update the `POSTGRES_ADMIN_PASSWORD` environment secret so the next deployment
  keeps it.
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
