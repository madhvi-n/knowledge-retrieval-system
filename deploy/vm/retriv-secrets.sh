#!/usr/bin/env bash
# Write Retriv's secrets from Key Vault into .env, signed in as the VM's managed identity (docs/deployment.md).
#
#   KEY_VAULT_URL=https://<vault>.vault.azure.net retriv-secrets.sh <path to .env>
#
# retriv.sh deploy runs it before starting a release when KEY_VAULT_URL is set in .env. Every value is fetched before
# anything is written: one failed lookup stops the script and leaves .env as it was. The other lines of .env are kept.
# The identity needs "Key Vault Secrets User" on each secret named below. Needs only curl and jq.
set -euo pipefail
umask 077

env_file="${1:?usage: retriv-secrets.sh <path to .env>}"
vault="${KEY_VAULT_URL:?set KEY_VAULT_URL, for example https://<vault>.vault.azure.net}"
vault="${vault%/}"
[[ "$vault" =~ ^https://[a-z0-9-]+\.vault\.azure\.net$ ]] || { echo "KEY_VAULT_URL is not a Key Vault address" >&2; exit 1; }
imds='http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https://vault.azure.net'

tok="$(curl -sf -H Metadata:true "$imds" | jq -er .access_token)" || { echo "the VM's identity gave no token" >&2; exit 1; }
# The token goes to curl on stdin, not on its command line, where other users of this shared VM could read it (ps).
get() {
  printf 'header = "Authorization: Bearer %s"\n' "$tok" |
    curl -sf -K - "$vault/secrets/$1?api-version=7.4" | jq -er .value ||
    { echo "could not read secret $1 from $vault" >&2; return 1; }
}

# Fetch everything first: a failed lookup inside `echo "X=$(get ...)"` would not stop the script under set -e.
secret_key="$(get retriv-secret-key)"
totp_key="$(get retriv-totp-encryption-key)"
pg_pw="$(get retriv-postgres-password)"
app_db_pw="$(get retriv-runtime-db-password)"
redis_pw="$(get retriv-redis-password)"
ai_key="$(get aiservices-key)"
gemini_key="$(get gemini-api-key)"
ai_conn="$(get appinsights-connection-string)"

tmp="$(mktemp "$env_file.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
grep -v -E '^(SECRET_KEY|TOTP_ENCRYPTION_KEY|POSTGRES_PASSWORD|RUNTIME_DB_PASSWORD|REDIS_PASSWORD|AZURE_OPENAI_KEY|DOCUMENT_INTELLIGENCE_KEY|GEMINI_API_KEY|APPLICATIONINSIGHTS_CONNECTION_STRING)=' "$env_file" >"$tmp" || true
cat >>"$tmp" <<ENV
SECRET_KEY=$secret_key
TOTP_ENCRYPTION_KEY=$totp_key
POSTGRES_PASSWORD=$pg_pw
RUNTIME_DB_PASSWORD=$app_db_pw
REDIS_PASSWORD=$redis_pw
AZURE_OPENAI_KEY=$ai_key
DOCUMENT_INTELLIGENCE_KEY=$ai_key
GEMINI_API_KEY=$gemini_key
APPLICATIONINSIGHTS_CONNECTION_STRING=$ai_conn
ENV
chmod 600 "$tmp"
mv "$tmp" "$env_file"
trap - EXIT
echo "wrote 9 settings from $vault into $env_file"
