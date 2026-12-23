# Deploying Retriv to the shared Azure VM

Retriv runs on the shared Azure VM `<vm-name>` (resource group `<resource-group>`) in its own folder (`~/<folder>`,
default `retriv`) and its own Compose project (`retriv` unless `COMPOSE_PROJECT_NAME` says otherwise). Other apps may
live on the same machine and own ports 80 and 443. Nothing here stops, restarts or reads them. Retriv listens only on the VM's loopback port 8081, so you reach it through an SSH tunnel.

## Status: verified

The Playwright deployment ran end to end against the VM: 11 of 11 steps passed, including the browser checks through
the SSH tunnel (sign-in, every admin page against the real API, upload, processing, a streamed answer with a cited
source, security headers, no browser errors) and a final check that the other apps' containers were exactly as before.
The GitHub Actions path (`deploy.yml`, `retriv.sh`, images from GHCR) is written but **has not completed a run yet**: it
needs the deploy user, key and secrets below. Answers use the offline stand-in model until `ANTHROPIC_API_KEY` is given.

## What is on the VM

```
~/<username>/
├── deploy/vm/          # compose file, .env (secrets, mode 600, never committed)
├── retriv.sh           # deploy / rollback / status (from the pipeline)
├── releases/<vX.Y.Z>/  # one folder per release; the last five are kept
└── state/              # current, previous, history.log
```

Containers (project `retriv`): `api`, `worker`, `web` (127.0.0.1:8081), `postgres`, `redis`, `otel-collector` (only when
Application Insights is configured, see "Azure services"), and `migrate`, a one-off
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
| GitHub environment `production` (secrets) | `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS` | The VM's address, the deploy user, its private key and the VM's pinned host key |
| GitHub environment `production` (secrets) | `VM_HOME`, `VM_USER`, `VM_FOLDER` | Where the folder is on the VM and who owns it (see "The home folder"). Secrets, not variables: the repository is public and variables print in the Actions logs |
| `.env` on the VM | `COMPOSE_PROJECT_NAME`, `ALLOWED_HOSTS`, `SITE_ADDRESS`, `WEB_PORT`, `PROXY_NETWORK`, ... | See `deploy/vm/.env.example` |

The images are pushed to `ghcr.io/<repository owner>/retriv-api` and `retriv-web`; the owner is taken from the repository.

## Two ways to deploy

| | How | When |
| --- | --- | --- |
| **GitHub Actions** (`.github/workflows/deploy.yml`) | Push a version tag (`git tag -a v1.0.0 -m v1.0.0 && git push origin v1.0.0`, see [releases.md](releases.md)), then approve the deploy. Roll back with `rollback.yml` | Normal use. Builds the images in CI |
| **Playwright** (`web/e2e-deploy`) | `cd web && npx playwright test -c playwright.deploy.config.ts` | First-time setup from a laptop (creates the folder, the `.env` with fresh secrets and the admin), and a full browser check. Builds the images on the VM from the copied source |

The Playwright set-up runs every step through `az ssh vm` as you. The pipeline uses plain SSH as its own deploy user,
so it needs no Azure sign-in.

## What the pipeline does

```
a vX.Y.Z tag is pushed
  └─ verify   the tag is on main, matches pyproject.toml and web/package.json, and CI passed on that commit
  └─ build    build the API and web images once → scan (Trivy, fixable criticals fail) → push to GHCR → record digests
  └─ deploy   waits for a reviewer to approve (the production environment)
              → ssh with the deploy key → copy compose + retriv.sh and a release.env holding the two digests
              → docker login with this job's own short-lived token → retriv.sh deploy → docker logout → /api/health
  └─ publish  a GitHub Release for the tag, with the image digests (only when the deploy succeeded)
```

Nothing deploys when `main` changes; only a tag does. A merged pull request waits on `main` until you tag it.

1. **Build (GitHub-hosted runner).** `ghcr.io/<owner>/retriv-api` (also runs the worker) and `retriv-web`, tagged
   `<version>`, `<major>.<minor>` and `sha-<commit>`, and referred to afterwards only by digest. What CI tested is
   exactly what runs.
2. **Deploy.** Only the Compose file and scripts travel to `~/<username>/releases/<vX.Y.Z>/`; the code is
   already in the images. The registry is private, so the job hands the VM its own token (valid only while the job
   runs) to pull with, then logs out again. No registry password is stored anywhere.
3. **`retriv.sh deploy`** pulls the images, starts them, waits up to 5 minutes for the API to report healthy, and on
   failure starts the previous release again. Data volumes are never touched.
4. **Publish.** Only a version that deployed gets a GitHub Release, so every release on the Releases page is one
   that ran in production.
5. **Rollback.** Actions, **rollback**, Run workflow (on `main`), with a reason. Leave the version empty to start
   the release before the current one (its images are still on the VM), or give a published `vX.Y.Z` whose folder
   is still on the VM. On the VM itself: `retriv.sh rollback`. A rollback also waits for approval.
6. **A failed deploy.** Fix the cause on `main`, bump the patch version and tag again; or, if nothing in the
   repository was wrong (the VM was down, say), Actions, **deploy**, Run workflow with the tag as the ref.

`retriv.sh` keeps the last five releases and records `current` and `previous` in `state/`. On the VM:
`~/<username>/retriv.sh status`.

Database changes stay forward-only and additive, so going back one release never needs a database restore. As a
safety net each deploy takes a backup first (see Backups and restore below).

## One-time setup

The pipeline reaches the VM over plain SSH with a key of its own, the same way other projects on shared VMs deploy. It
does not sign in to Azure, so it needs no app registration and no Azure role, and nobody has to grant one. All you need
is your own `sudo` login on the VM (the *Virtual Machine Administrator Login* role you already use for `az ssh vm`) and
admin rights on the GitHub repository.

1. **First run from a laptop** with the Playwright command above. It creates `~/<folder>/.env`, which holds the secrets
   and stays on the VM. Note the folder's owner and path: `az ssh vm -g <resource-group> -n <vm-name> -- 'id -un; id -u; echo $HOME'`.
2. **On the VM: a deploy user with a key and narrow `sudo`.** Sign in with `az ssh vm -g <resource-group> -n <vm-name>`, then:

   ```bash
   # The deploy user: no password, key sign-in only
   sudo useradd --create-home --shell /bin/bash retriv-deploy
   sudo passwd -l retriv-deploy

   # It may run commands as the folder's owner (<owner-uid> is `id -u` from step 1), and log Docker in and out of GHCR.
   # Everything else (docker compose, backups) runs as the owner, through retriv.sh.
   printf '%s\n' \
     'retriv-deploy ALL=(#<owner-uid>) NOPASSWD: ALL' \
     'retriv-deploy ALL=(root) NOPASSWD: /usr/bin/docker login ghcr.io *, /usr/bin/docker logout ghcr.io' \
     | sudo tee /etc/sudoers.d/retriv-deploy
   sudo chmod 440 /etc/sudoers.d/retriv-deploy && sudo visudo -c
   ```

   The owner itself needs password-less `sudo` for Docker, because `retriv.sh` runs `sudo docker compose`. An Entra
   user with the *Virtual Machine Administrator Login* role already has it (`sudo -n true` succeeds).
3. **The deploy key.** Generate it on your laptop. The private half goes only into GitHub; delete it locally afterwards.

   ```bash
   ssh-keygen -t ed25519 -N "" -C "github-actions-retriv-deploy" -f ./retriv_deploy_key
   # copy the public half to the VM (restrict: no port forwarding, agent or X11)
   az ssh vm -g <resource-group> -n <vm-name> -- "sudo install -d -m 700 -o retriv-deploy -g retriv-deploy ~retriv-deploy/.ssh && \
     echo 'restrict $(cat ./retriv_deploy_key.pub)' | sudo tee ~retriv-deploy/.ssh/authorized_keys >/dev/null && \
     sudo chown retriv-deploy:retriv-deploy ~retriv-deploy/.ssh/authorized_keys && sudo chmod 600 ~retriv-deploy/.ssh/authorized_keys"

   # check it signs in and can act as the owner (prints the owner's name)
   ssh -i ./retriv_deploy_key retriv-deploy@<vm-public-ip> 'sudo -n -u <owner> id -un'
   ```

   The VM's network security group must allow port 22 from GitHub's runners (an `SSH` rule open to any source does).
4. **GitHub: secrets on the `production` environment.** Everything here is a **secret**, not a variable: the
   repository is public, variables print in plain text in the Actions logs, and the owner's name can be a work email. Compare the `ssh-keyscan` fingerprint with the one on the VM
   (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) before saving it.

   ```bash
   gh secret set DEPLOY_HOST --env production --body <vm-public-ip>
   gh secret set DEPLOY_USER --env production --body retriv-deploy
   gh secret set DEPLOY_SSH_KEY --env production < ./retriv_deploy_key
   ssh-keyscan -t ed25519 <vm-public-ip> | gh secret set DEPLOY_KNOWN_HOSTS --env production

   gh secret set VM_HOME --env production --body /home/<owner-home>   # the owner's home from step 1
   gh secret set VM_USER --env production --body <owner>              # the owner, for example alice@example.com
   gh secret set VM_FOLDER --env production --body <folder>           # the folder under it (default: retriv)
   gh secret set PROD_URL --env production --body https://<public-address>  # checked from outside after each deploy (optional)

   rm ./retriv_deploy_key
   ```

   The `AZURE_*` and `VM_*` variables an earlier version of this workflow used are no longer read; delete them
   (`gh variable delete <name> --env production`).
5. **GitHub: who may deploy, and from where.** On the `production` environment (Settings > Environments), add yourself
   as a required reviewer, and allow deployments from the `main` branch (rollbacks) and tags matching `v*` (deploys):

   ```bash
   repo=<owner>/<repo>
   gh api -X PUT repos/$repo/environments/production --input - <<EOF
   {"reviewers": [{"type": "User", "id": $(gh api user -q .id)}],
    "deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
   EOF
   gh api repos/$repo/environments/production/deployment-branch-policies -f name=main -f type=branch
   gh api repos/$repo/environments/production/deployment-branch-policies -f name='v*' -f type=tag
   ```

   Each deploy then waits under **Review deployments** in the run until you approve it.

Until steps 2 to 5 are done the workflow builds and scans the images, then stops at "Install the deploy key" and
changes nothing on the VM.

**The home folder.** The pipeline signs in as `retriv-deploy`, so its `~` is not the home folder the Playwright set-up
used (where `.env`, the releases and the backups already are). The workflow therefore uses the folder's absolute path
(`VM_HOME`/`VM_FOLDER`) and runs every command as the user who owns it (`sudo -u <VM_USER> ...`). If the deploy user and
the owner are the same Linux user, leave `VM_HOME` and `VM_USER` empty and the folder is `$HOME/<folder>`. Values that
are not a plain path or name stop the run before anything is sent. If the folder is not where you expect,
`retriv.sh status` on the VM says where it is looking.

**Rotating or revoking the key.** Generate a new pair, replace the line in `~retriv-deploy/.ssh/authorized_keys` and the
`DEPLOY_SSH_KEY` secret. To cut the pipeline off at once, empty that file or `sudo usermod --expiredate 1 retriv-deploy`.

## How the containers are locked down

`deploy/vm/docker-compose.yml` runs every container with all Linux capabilities dropped (only the few each image
needs are added back), `no-new-privileges`, a memory and CPU limit, and logs rotated at 10 MB x 5 files. The API,
worker, web, Postgres and Redis also have a read-only root file system (scratch space is a tmpfs, data is on volumes).
Limits for the API and worker can be raised in `.env` (`API_MEM_LIMIT`, `API_CPUS`, `WORKER_MEM_LIMIT`, `WORKER_CPUS`).

- **Networks.** `front` joins web and API. `back` is internal (no route out) and joins only the API, worker, Postgres and
  Redis, so the internet-facing web container cannot reach the data stores. The worker also has an `egress` network
  to reach model providers. `telemetry` is internal and joins only the API, the worker and the OpenTelemetry collector,
  which alone also has `egress` to reach Application Insights.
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
  also copy them off the machine: set `BACKUP_BLOB_URL` (see "Azure services") and every backup is copied to Blob
  storage. Try a restore on a scratch Compose project (`COMPOSE_PROJECT_NAME=<scratch>`) now and then.
- **Copy to Blob storage.** With `BACKUP_BLOB_URL` set, `retriv.sh backup` streams both files to that container as the
  VM's managed identity. A failed copy is logged (`upload ... failed` in `state/history.log`, a warning in the output)
  but does not fail the backup or stop a deploy, because the local copy exists.

## Azure services

Each of these is off until its setting is in the VM's `.env`, so a release can ship before the Azure side is ready.
Everything signs in as the VM's system-assigned managed identity (no stored Azure credential), and because the VM is
shared, each role is granted on one secret or one container, not on the whole vault or account. `retriv.sh` needs
only `curl` and `jq` for this; the access token goes to `curl` on standard input, never on its command line.

| Setting in `.env` | What happens | Role the VM's identity needs |
| --- | --- | --- |
| `KEY_VAULT_URL=https://<vault>.vault.azure.net` | Every deploy first runs `retriv-secrets.sh`, which reads 8 secrets and rewrites 9 lines of `.env` (mode 600; other lines are kept). One failed lookup stops the deploy with `.env` untouched | Key Vault Secrets User on each of: `retriv-secret-key`, `retriv-totp-encryption-key`, `retriv-postgres-password`, `retriv-runtime-db-password`, `retriv-redis-password`, `aiservices-key`, `gemini-api-key`, `appinsights-connection-string` |
| `BACKUP_BLOB_URL=https://<account>.blob.core.windows.net/<container>` | Every backup is also copied to that container | Storage Blob Data Contributor on that container |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` (written by the step above) | `retriv.sh` starts `otel-collector` (`deploy/vm/otel-collector.yaml`), which forwards traces and metrics to Application Insights. Set `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318` so the API and worker send to it | none (the connection string authorises it) |
| `ANSWER_PROVIDER=azure_openai`, `AZURE_OPENAI_ENDPOINT` | Answers from an Azure OpenAI deployment; set the answer model to the deployment's name on the Settings page. `AZURE_OPENAI_REASONING_EFFORT` (default `low`) keeps GPT-5-family reasoning tokens from using up the answer cap; empty it for an older deployment | none (`AZURE_OPENAI_KEY` from the vault) |
| `FILE_STORE=azure_blob`, `AZURE_STORAGE_ACCOUNT_URL`, `AZURE_STORAGE_CONTAINER` | Uploaded files are kept in Blob storage. Files uploaded before the switch stay on the volume and are not found: upload them again | Storage Blob Data Contributor on that container |
| `DOCUMENT_INTELLIGENCE_ENDPOINT` | Pages with no text layer are sent to Document Intelligence `prebuilt-read` | none (`DOCUMENT_INTELLIGENCE_KEY` from the vault) |

Rolling back: model and telemetry settings can be switched back freely. Switching `FILE_STORE` back to `local` hides
files uploaded since the switch, so do that only together with a restore from backup.

## Secrets: what goes where

| Secret or value | Where it lives | Why |
| --- | --- | --- |
| VM address, deploy user, deploy key, VM host key | GitHub environment **secrets** (`production`) | The key signs in to the VM as `retriv-deploy`; its `sudo` reaches only the folder's owner and `docker login`/`logout` |
| Registry pull token | GitHub's automatic `GITHUB_TOKEN`, valid for the run only | Nothing to store |
| `SECRET_KEY`, `TOTP_ENCRYPTION_KEY`, `POSTGRES_PASSWORD`, `RUNTIME_DB_PASSWORD`, `REDIS_PASSWORD` | `~/<username>/.env` on the VM (mode 600), generated once (`retriv.sh` adds the last two if they are missing). With `KEY_VAULT_URL` set, the vault is the source and each deploy rewrites them from it (see "Azure services") | Never pass through GitHub. The database owner's `POSTGRES_PASSWORD` reaches only the migrate and Postgres containers; the API and worker get `RUNTIME_DB_PASSWORD`, for a login that cannot touch the audit log's history |
| `ANTHROPIC_API_KEY` (optional) | On the VM in `.env`, or as a GitHub environment **secret** if you want it rotated from GitHub | A real key: never in the repository or in chat |
| `POSTHOG_KEY`, `POSTHOG_HOST`, `POSTHOG_ORIGINS`, `ORGANISATION_NAME`, `COOKIE_POLICY_CONTACT` | `.env` on the VM | Public project settings, not secrets |

To manage the Claude key from GitHub: `gh secret set ANTHROPIC_API_KEY --env production` (it prompts for the value), and
extend the deploy step to write it into the VM's `.env` through standard input so it never appears in a log.

## Reaching it

```bash
az ssh vm -g <resource-group> -n <vm-name> -- -L 18081:127.0.0.1:8081
# then open http://localhost:18081
```

Public HTTPS needs ports 80 and 443, which another app's reverse proxy may hold. Then that proxy serves Retriv too (a
site in its configuration, agreed with its owner) and reaches the web container by name, `<project>-web-1:80`, over a
Docker network the two share. Name that network in `.env` as `PROXY_NETWORK`: recreating the web container (every
deploy does) drops it from any network the Compose file does not declare, and `retriv.sh` joins it again after each
start. Without it the public address answers 502 while the app itself is healthy. Set `PROD_URL` (above) so the deploy
also checks the public address from outside and fails if it does not answer.

Without such a proxy, an outbound tunnel such as ngrok opens no ports.
