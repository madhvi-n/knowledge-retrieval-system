# Deploying Retriv to the shared Azure VM

Retriv runs on the shared Azure VM `<vm-name>` (resource group `<resource-group>`) in its own folder (`~/<folder>`,
default `retriv`) and its own Compose project (`retriv` unless `COMPOSE_PROJECT_NAME` says otherwise). Other apps may
live on the same machine and own ports 80 and 443. Nothing here stops, restarts or reads them. Retriv listens only on the VM's loopback port 8081, so you reach it through an SSH tunnel.

## Status: verified

The Playwright deployment ran end to end against the VM: 11 of 11 steps passed, including the browser checks through
the SSH tunnel (sign-in, every admin page against the real API, upload, processing, a streamed answer with a cited
source, security headers, no browser errors) and a final check that the other apps' containers were exactly as before.
The GitHub Actions path (`deploy-vm.yml`, `retriv.sh`, images from GHCR) is written and passes `actionlint` but **has not run yet**: it needs the Azure
sign-in below. Answers use the offline stand-in model until `ANTHROPIC_API_KEY` is given.

## What is on the VM

```
~/<username>/
├── deploy/vm/          # compose file, .env (secrets, mode 600, never committed)
├── retriv.sh           # deploy / rollback / status (from the pipeline)
├── releases/<commit>/  # one folder per release; the last five are kept
└── state/              # current, previous, history.log
```

Containers (project `retriv`): `api`, `worker`, `web` (127.0.0.1:8081), `postgres`, `redis`, and `migrate`, a one-off
step that runs to completion on every start (it applies the migrations as the database owner and sets up the limited
database login the API and worker use, so it shows as `Exited (0)` afterwards). Data lives in the
Docker volumes `appdata` and `pgdata`. Check with `sudo docker compose -p retriv ps` in `deploy/vm`.

## Sharing the VM

Retriv is one tenant of a machine other apps use. It keeps to its own folder and Compose project, publishes only
127.0.0.1:8081 (no ports 80 or 443), and `retriv.sh` and the Playwright set-up touch only containers of that project.
Rollback starts the previous release (data is never changed, because migrations are additive); each deploy also takes a backup.

## Settings you provide

Nothing about your Azure subscription, machine or people is written into the repository. You supply it as variables:

| Where | Name | Meaning |
| --- | --- | --- |
| Playwright deploy (environment) | `DEPLOY_RESOURCE_GROUP`, `DEPLOY_VM_NAME` | The Azure resource group and VM. **Required**, there is no default |
| Playwright deploy | `DEPLOY_FOLDER` (default `retriv`), `COMPOSE_PROJECT_NAME` (default `retriv`) | Folder in your home on the VM, and the Compose project name |
| Playwright deploy | `DEPLOY_ADMIN_EMAIL` (default `admin@example.com`), `ANTHROPIC_API_KEY` (optional) | The first admin's address; a real model key (otherwise the stand-in is used) |
| Playwright deploy, removing | `DEPLOY_ACTION=down`, `DEPLOY_CONFIRM=<folder name>`, `DEPLOY_SKIP_BACKUP=1` (optional) | Removing deletes the database, the files and the `.env`. It needs the folder name as confirmation and first keeps a last backup in `~/<folder>-final-backup` |
| Playwright remote checks | `REMOTE_URL`, `REMOTE_ADMIN_EMAIL`, `REMOTE_ADMIN_PASSWORD` | The address to check and an admin to sign in with |
| GitHub environment `production` (variables) | `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`, `AZURE_VM_NAME` | The pipeline's Azure identity and target |
| GitHub environment `production` (variables) | `VM_HOME`, `VM_USER`, `VM_FOLDER` | Where the folder is on the VM and who owns it (see "The home folder") |
| `.env` on the VM | `COMPOSE_PROJECT_NAME`, `ALLOWED_HOSTS`, `SITE_ADDRESS`, `WEB_PORT`, ... | See `deploy/vm/.env.example` |

The images are pushed to `ghcr.io/<repository owner>/retriv-api` and `retriv-web`; the owner is taken from the repository.

## Two ways to deploy

| | How | When |
| --- | --- | --- |
| **GitHub Actions** (`.github/workflows/deploy-vm.yml`) | Runs by itself after CI passes on `main`; or Actions, **deploy-vm**, Run workflow (choose `deploy` or `rollback`) | Normal use. Builds the images in CI |
| **Playwright** (`web/e2e-deploy`) | `cd web && npx playwright test -c playwright.deploy.config.ts` | First-time setup from a laptop (creates the folder, the `.env` with fresh secrets and the admin), and a full browser check. Builds the images on the VM from the copied source |

Both run every step through `az ssh vm`, the same transport other pipelines on the machine can use.

## What the pipeline does

```
CI passes on main
  └─ build   build the API and web images once → scan (Trivy, fixable criticals fail) → push to GHCR → record digests
  └─ deploy  Azure OIDC sign-in → az ssh vm → copy compose + retriv.sh and a release.env holding the two digests
             → docker login with this job's own short-lived token → retriv.sh deploy → docker logout → /api/health
```

1. **Build (GitHub-hosted runner).** `ghcr.io/<owner>/retriv-api` (also runs the worker) and `retriv-web`, tagged
   with the commit and referred to afterwards only by digest. What CI tested is exactly what runs.
2. **Deploy.** Only the Compose file and scripts travel to `~/<username>/releases/<commit>/`; the code is
   already in the images. The registry is private, so the job hands the VM its own token (valid only while the job
   runs) to pull with, then logs out again. No registry password is stored anywhere.
3. **`retriv.sh deploy`** pulls the images, starts them, waits up to 5 minutes for the API to report healthy, and on
   failure starts the previous release again. Data volumes are never touched.
4. **Rollback.** `retriv.sh rollback`, or Actions, **deploy-vm**, Run workflow, `rollback`. The previous images are
   still on the VM, so nothing is pulled or rebuilt.

`retriv.sh` keeps the last five releases and records `current` and `previous` in `state/`. On the VM:
`~/<username>/retriv.sh status`.

Database changes stay forward-only and additive, so going back one release never needs a database restore. As a
safety net each deploy takes a backup first (see Backups and restore below).

## One-time setup

Nobody signs in while the pipeline runs. You set up a trust link between GitHub and Azure once. Needs `az login` as
someone who may create an app registration and assign a role on the VM (otherwise ask whoever administers the
subscription to run step 2).

1. **First run from a laptop** with the Playwright command above. It creates `~/<username>/.env`, which holds
   the secrets and stays on the VM.
2. **Azure: an identity for the pipeline, trusted only for this repo's `production` environment, allowed on this one VM.**

   ```bash
   APP_ID=$(az ad app create --display-name retriv-github-deploy --query appId -o tsv)
   az ad sp create --id "$APP_ID"

   az ad app federated-credential create --id "$APP_ID" --parameters '{
     "name": "retriv-vm",
     "issuer": "https://token.actions.githubusercontent.com",
     "subject": "repo:<owner>/<repo>:environment:production",
     "audiences": ["api://AzureADTokenExchange"]}'

   az role assignment create --assignee "$APP_ID" --role "Virtual Machine Administrator Login" \
     --scope "$(az vm show -g <resource-group> -n <vm-name> --query id -o tsv)"
   ```

   No password or key is created. Each run gets a short-lived token that Azure accepts only for this repository and
   environment. Keep the role scoped to the VM; do not use a wider one.
3. **GitHub: the environment `production` and its variables** (the IDs are not secret, so they are variables):

   ```bash
   gh variable set AZURE_CLIENT_ID --env production --body "$APP_ID"
   gh variable set AZURE_TENANT_ID --env production --body "$(az account show --query tenantId -o tsv)"
   gh variable set AZURE_SUBSCRIPTION_ID --env production --body "$(az account show --query id -o tsv)"
   gh variable set AZURE_RESOURCE_GROUP --env production --body <resource-group>
   gh variable set AZURE_VM_NAME --env production --body <vm-name>
   ```

Until steps 2 and 3 are done the workflow builds and scans the images, then fails at the Azure sign-in and changes
nothing on the VM.

**The home folder.** The pipeline signs in to the VM as its own identity, so its `~` is not the home folder the
Playwright set-up used (where `.env`, the releases and the backups already are). The workflow therefore uses the
folder's absolute path and runs every command as the user who owns it. Set these three variables on the `production` environment:

```bash
gh variable set VM_HOME --env production --body /home/<username>    # absolute home of the user the Playwright set-up signed in as
gh variable set VM_USER --env production --body <username>          # the same user: the pipeline runs `sudo -u <username> ...`
gh variable set VM_FOLDER --env production --body <folder>          # the folder under it (default: retriv)
```

The pipeline's identity needs `sudo` on the VM (the *Virtual Machine Administrator Login* role gives it). If the
pipeline and the Playwright set-up use the same Linux user, leave `VM_HOME` and `VM_USER` empty and the folder is
`$HOME/<folder>`. Values that are not a plain path or name stop the run before anything is sent. The first real run of this
path has not happened yet, so watch it: if the folder is not where you expect, `retriv.sh status` on the VM says
where it is looking.

## How the containers are locked down

`deploy/vm/docker-compose.yml` runs every container with all Linux capabilities dropped (only the few each image
needs are added back), `no-new-privileges`, a memory and CPU limit, and logs rotated at 10 MB x 5 files. The API,
worker, web, Postgres and Redis also have a read-only root file system (scratch space is a tmpfs, data is on volumes).
Limits for the API and worker can be raised in `.env` (`API_MEM_LIMIT`, `API_CPUS`, `WORKER_MEM_LIMIT`, `WORKER_CPUS`).

- **Networks.** `front` joins web and API. `back` is internal (no route out) and joins only the API, worker, Postgres and
  Redis, so the internet-facing web container cannot reach the data stores. The worker also has an `egress` network
  to reach model providers.
- **Redis has a password** (`REDIS_PASSWORD` in `.env`; `retriv.sh` adds one to an older `.env` the first time) and keeps
  nothing on disk.
- **Readiness.** `/api/health` is a cheap "the process is up" answer. `/api/health/ready` also asks Postgres and Redis
  and answers 503 if either fails. The API's container health check, `retriv.sh` (which also checks the worker stays
  up) and the pipeline's final check all use it; `retriv.sh status` shows it.
- **Client address.** nginx writes the address it saw into `X-Forwarded-For`, so the API logs and rate-limits the real
  client. With the optional Caddy profile set `TRUSTED_PROXY` in `.env` to Caddy's address or network so its headers
  are believed; `FORWARDED_ALLOW_IPS` limits who the API believes (default: Docker's private ranges).

## Backups and restore

Everything Retriv keeps is in two Docker volumes: the database (`pgdata`) and the uploaded files with the local search
index (`appdata`). `retriv.sh` backs both up together into `~/<folder>/backups/`:

```bash
~/<folder>/retriv.sh backup                       # one backup now
ls -l ~/<folder>/backups                          # retriv-<UTC time>.dump  and  retriv-<UTC time>.appdata.tar
~/<folder>/retriv.sh restore retriv-<UTC time> --yes
```

- `<...>.dump` is `pg_dump` in custom format of the `retriv` database; `<...>.appdata.tar` is a tar of `/data`. Both are
  mode 600 in a mode 700 folder, and the newest 7 pairs are kept (`KEEP_BACKUPS`, default 7).
- **Every deploy that follows a previous release takes a backup first** and stops if it cannot (`SKIP_BACKUP=1`
  overrides, for an emergency only). That is the copy to go back to if a migration goes wrong.
- **Restore** replaces all current data. It checks the dump is readable, stops the API and worker, loads the database
  and the files, starts them again and waits for health. Restoring needs a deployed release (the stack is created
  by a deploy first, then restored). The `.env` is not part of a backup: keep a copy of `TOTP_ENCRYPTION_KEY` and the other two
  generated secrets somewhere safe, or two-step sign-in cannot be recovered.
- **Daily backup** (suggested, not installed by anything here). Add this to the crontab of the user that owns the
  folder (`crontab -e`), at a quiet hour:

  ```
  15 2 * * * /home/<user>/<folder>/retriv.sh backup >> /home/<user>/<folder>/state/backup.log 2>&1
  ```

  The user needs the same `sudo` rights for Docker that the deploy has. The backups sit on the VM's own disk, so
  also copy them off the machine (for example to a storage account with soft delete) and try a restore on a
  scratch Compose project (`COMPOSE_PROJECT_NAME=<scratch>`) now and then.

## Secrets: what goes where

| Secret or value | Where it lives | Why |
| --- | --- | --- |
| Azure client, tenant, subscription IDs, resource group, VM name | GitHub environment **variables** (`production`) | Not secret; useless without GitHub's one-time token |
| Registry pull token | GitHub's automatic `GITHUB_TOKEN`, valid for the run only | Nothing to store |
| `SECRET_KEY`, `TOTP_ENCRYPTION_KEY`, `POSTGRES_PASSWORD`, `RUNTIME_DB_PASSWORD`, `REDIS_PASSWORD` | `~/<username>/.env` on the VM (mode 600), generated once (`retriv.sh` adds the last two if they are missing) | Never pass through GitHub. The database owner's `POSTGRES_PASSWORD` reaches only the migrate and Postgres containers; the API and worker get `RUNTIME_DB_PASSWORD`, for a login that cannot touch the audit log's history |
| `ANTHROPIC_API_KEY` (optional) | On the VM in `.env`, or as a GitHub environment **secret** if you want it rotated from GitHub | A real key: never in the repository or in chat |
| `POSTHOG_KEY`, `POSTHOG_HOST`, `POSTHOG_ORIGINS`, `ORGANISATION_NAME`, `COOKIE_POLICY_CONTACT` | `.env` on the VM | Public project settings, not secrets |

To manage the Claude key from GitHub: `gh secret set ANTHROPIC_API_KEY --env production` (it prompts for the value), and
extend the deploy step to write it into the VM's `.env` through standard input so it never appears in a log.

## Reaching it

```bash
az ssh vm -g <resource-group> -n <vm-name> -- -L 18081:127.0.0.1:8081
# then open http://localhost:18081
```

Public HTTPS would need ports 80 and 443. Another app may hold them, so that needs its owner's agreement (a Retriv site in
their reverse proxy) or an outbound tunnel such as ngrok, which opens no ports.
