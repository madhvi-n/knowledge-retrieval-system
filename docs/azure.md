# Running Retriv on Azure (Container Apps templates)

> **Status: a design reference, not the deployment.** The deployment is the single `production` environment on a VM
> ([deployment.md](deployment.md)), and it counts as the Azure deployment of this project. Nothing in this page has run:
> the Container Apps templates and the scripts around them were written and tested against emulators, then set aside
> because the subscription cannot be written to. Keep it as the design for a move later; fix the items in
> [security/audit-during-deployment.md](security/audit-during-deployment.md) (D12) first.

This page explains what runs where, how to set it up once, and what the pipeline does after that. Read
[runbook.md](runbook.md) for day-to-day operation (deploy, roll back, restore, alerts).

**What has been verified.** The templates compile (`az bicep build`, checked in CI), the workflows pass
`actionlint`, and every Azure client is tested against a stand-in or an emulator: Blob Storage against the
Azurite emulator with the real Azure SDK, AI Search and Service Bus against in-memory fakes of their REST and
SDK interfaces. **Nothing here has been deployed to a real Azure subscription**, so expect to fix small things
the first time (a role that takes a minute to propagate, a name that is already taken, a quota).

## What runs where

| Piece | Azure service | Why |
| --- | --- | --- |
| API, worker, web app | Container Apps (one environment, three apps, revisions kept side by side) | Scales on requests and on the queue; rollback is moving traffic between revisions |
| Database | Postgres flexible server 16 | Users, documents, conversations, usage, audit, settings, job state |
| Search | AI Search | Passages (text, vectors, collection id) behind the same `SearchBackend` interface |
| Files | Blob Storage (private, no shared keys) | Uploaded originals, each under a generated key |
| Queue | Service Bus | A wake-up message per new job; Container Apps scales the worker on queue length |
| Cache and rate limits | Azure Cache for Redis | Answer cache and per-user limits |
| Secrets | Key Vault | Database URL, Redis URL, the app's own keys, model keys |
| Access | One user-assigned managed identity | Storage, search, queue, registry and Key Vault, with no keys in the environment |
| Traces and metrics | Any OTLP endpoint (SigNoz) | Off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set |

Jobs stay in Postgres: the Documents page reads their state and progress from there, and workers claim them with
`SELECT ... FOR UPDATE SKIP LOCKED`. Service Bus only wakes workers sooner and drives autoscaling; if a message
is lost, the next poll still finds the job.

## The settings that choose Azure

Locally every one of these keeps its default and nothing Azure is needed.

| Variable | Values | Needed when |
| --- | --- | --- |
| `SEARCH_BACKEND` | `local` (default), `azure_search` | `AZURE_SEARCH_ENDPOINT` (and, for development only, `AZURE_SEARCH_KEY`) |
| `FILE_STORE` | `local` (default), `azure_blob` | `AZURE_STORAGE_ACCOUNT_URL`, or `AZURE_STORAGE_CONNECTION_STRING` for Azurite; `AZURE_STORAGE_CONTAINER` |
| `JOB_QUEUE` | `postgres` (default), `servicebus` | `SERVICEBUS_NAMESPACE`, or `SERVICEBUS_CONNECTION_STRING` for an emulator; `SERVICEBUS_QUEUE` |
| `AZURE_CLIENT_ID` | the managed identity's client id | Tells the Azure libraries which identity to use |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | an OTLP/HTTP URL | You want traces and metrics |

The app refuses to start when a choice is made without what it needs, and in production when the usual
safety settings are off.

## One-time setup

1. **A resource group** for each environment, for example `retriv-staging-rg` and `retriv-prod-rg`.
2. **A GitHub sign-in to Azure without a stored secret.** Create an Entra app registration, add a federated
   credential for each GitHub environment (`staging`, `production`; subject
   `repo:<owner>/<repo>:environment:<name>`), and give it `Contributor` plus `User Access Administrator` on the
   resource group (the templates assign roles to the managed identity).
3. **GitHub environments.** Create `staging` and `production`. On each set the variables `AZURE_CLIENT_ID`,
   `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`, `WEB_ORIGIN` (the public https address)
   and `WEB_HOST` (its host name), and the secret `POSTGRES_ADMIN_PASSWORD`. On `production` add required
   reviewers.
4. **First deployment.** Merge to `main`. The pipeline creates the infrastructure, builds the two images into the
   new registry, deploys them, and smoke-tests the web address.
5. **Secrets the app needs** (once per environment, after the vault exists). The templates write
   `database-url` and `redis-url` themselves; you add the rest:

   ```bash
   VAULT=$(az keyvault list -g <resource-group> --query '[0].name' -o tsv)
   az keyvault secret set --vault-name "$VAULT" --name secret-key --value "$(openssl rand -hex 32)"
   az keyvault secret set --vault-name "$VAULT" --name totp-encryption-key --value "$(openssl rand -base64 32 | tr '+/' '-_')"
   az keyvault secret set --vault-name "$VAULT" --name anthropic-api-key --value '<your key>'
   ```

   You need the `Key Vault Secrets Officer` role on the vault to do this. Revisions start only when every
   referenced secret exists, so the first deployment may wait until you have added them; re-run the workflow after.
6. **The first admin.** `api.dev_seed` refuses to run in production on purpose. Use the account command, which asks
   for the password at a prompt (there is no default account and no way to pass a password as an argument):

   ```bash
   az containerapp exec -g <resource-group> -n retriv-staging-api \
     --command "python -m api.users create-admin --email you@example.com --name 'Your Name'"
   ```

   Everyone else is invited from the Users page.

## Releasing

There is no pipeline for these templates yet. When one is added it would follow the shape of the VM pipeline in
[deployment.md](deployment.md): CI builds and scans the images, an OIDC sign-in with no stored secret deploys the exact
digests, a failed health check leaves the previous revision serving, and `scripts/rollback.py` moves traffic back.

## Try the Azure pieces on your machine

```bash
docker-compose up -d azurite          # the Blob emulator that is already in docker-compose.yml
# in .env: FILE_STORE=azure_blob and AZURE_STORAGE_CONNECTION_STRING=<Microsoft's published Azurite string>
```

Microsoft publishes the emulator's fixed account name and key in its documentation; they protect nothing, but
they are deliberately not copied into this repository's configuration. The test suite runs the Blob store
against Azurite when `AZURITE_BLOB_ENDPOINT` is set (CI does this).

## Things to know

- **Search statistics.** The local backend ranks keywords using only the collections you may read. Azure AI Search
  computes keyword statistics over the whole index, so a user's scores can be nudged by words in documents they
  cannot read. No text is returned, and the collection filter still applies to every query, but it is a
  difference from the local behaviour and is skipped in the shared contract test on purpose.
- **Searchable a moment later.** Azure makes new or removed passages searchable within a second or two of the
  write, not at the instant the document shows as ready.
- **A new embedding size starts a new index.** The size is part of the index name (`retriv-chunks-384`), so
  changing it creates an empty index that fills as documents are processed again. The old index is not deleted.
- **Postgres is open to Azure services.** The template allows connections from Azure services so the apps can
  reach it. Put it on a private network before holding real data.
- **Costs.** AI Search, Redis, Postgres and Service Bus Standard bill whether or not anyone uses the app. Staging
  is sized small (Basic search, burstable Postgres, Basic Redis).
