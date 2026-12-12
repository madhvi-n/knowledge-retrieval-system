# Deploying Retriv to the shared Azure VM

Retriv runs on `<vm-name>` in its own folder (`~/retriv`) and its own Compose project
(`retriv`). Another app (another-app) lives on the same machine and owns ports 80 and 443. Nothing here stops,
restarts or reads it. Retriv listens only on the VM's loopback port 8081, so you reach it through an SSH tunnel.

## Status: verified

The Playwright deployment ran end to end against the VM: 11 of 11 steps passed, including the browser checks through
the SSH tunnel (sign-in, every admin page against the real API, upload, processing, a streamed answer with a cited
source, security headers, no browser errors) and a final check that another-app's containers were exactly as before.
The GitHub Actions path (`deploy-vm.yml`, `retriv.sh`) is written but **has not run yet**: it needs the Azure
sign-in below. Answers use the offline stand-in model until `ANTHROPIC_API_KEY` is given.

## What is on the VM

```
~/retriv/
├── deploy/vm/          # compose file, .env (secrets, mode 600, never committed)
├── retriv.sh           # deploy / rollback / status (from the pipeline)
├── releases/<commit>/  # one folder per release; the last five are kept
└── state/              # current, previous, history.log
```

Containers (project `retriv`): `api`, `worker`, `web` (127.0.0.1:8081), `postgres`, `redis`. Data lives in the
Docker volumes `appdata` and `pgdata`. Check with `sudo docker compose -p retriv ps` in `deploy/vm`.

## How it compares with another-app's deployment

| | another-app | Retriv |
| --- | --- | --- |
| Transport | OIDC sign-in, `az ssh vm` | Same |
| Release unit | Image by digest from GHCR | Code at a commit, built on the VM (no registry to set up) |
| Rollback | `another-app.sh` restores previous image and data snapshot | `retriv.sh` starts the previous release; data is never changed, because migrations are additive |
| Public access | Own Caddy on 80/443 | None by default (SSH tunnel); ports 80/443 are another-app's |
| Where to look | `/opt/another-app` | `~/retriv` |

## Two ways to deploy

| | How | When |
| --- | --- | --- |
| **GitHub Actions** (`.github/workflows/deploy-vm.yml`) | Runs by itself after CI passes on `main`; or Actions, **deploy-vm**, Run workflow (choose `deploy` or `rollback`) | Normal use |
| **Playwright** (`web/e2e-deploy`) | `cd web && npx playwright test -c playwright.deploy.config.ts` | First-time setup from a laptop (creates the folder, the `.env` with fresh secrets and the admin), and a full browser check |

Both run every step through `az ssh vm`, the same transport another-app's pipeline uses.

## What the pipeline does

1. Checks out the commit that passed CI and signs in to Azure with OIDC (no stored secret).
2. Copies the code to `~/retriv/releases/<commit>` on the VM and refreshes `retriv.sh`.
3. `retriv.sh deploy` builds and starts that release, waits up to 5 minutes for the API to report healthy, and on
   failure starts the previous release again (data volumes are never touched).
4. Calls `/api/health` through the VM.

`retriv.sh` keeps the last five releases and records `current` and `previous` in `state/`. On the VM:
`~/retriv/retriv.sh status`, `... rollback`.

Database changes stay forward-only and additive, so going back one release never needs a database restore.

## One-time setup (needs someone who can manage Azure sign-in for this subscription)

1. **First run from a laptop** with the Playwright command above. It creates `~/retriv/.env`, which holds
   the secrets and stays on the VM.
2. **Azure sign-in for GitHub.** Reuse the Entra app registration that another-app's pipeline already uses if its owner
   agrees, adding a federated credential for this repository's `vm` environment (subject
   `repo:madhvi-n/knowledge-retrieval-system:environment:vm`). It needs permission to run `az ssh vm` on this one VM
   (the *Virtual Machine Administrator Login* role on the VM). Ask for a narrow scope; do not use a wider role.
3. **GitHub environment `vm`** with the variables `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`,
   `AZURE_RESOURCE_GROUP` (`<resource-group>`) and `AZURE_VM_NAME` (`<vm-name>`).

Until step 2 and 3 are done the workflow fails at the sign-in step and changes nothing.

## Reaching it

```bash
az ssh vm -g <resource-group> -n <vm-name> -- -L 18081:127.0.0.1:8081
# then open http://localhost:18081
```

Public HTTPS would need ports 80 and 443. another-app holds them, so that needs its owner's agreement (a Retriv site in
their Caddy) or an outbound tunnel such as ngrok, which opens no ports.
