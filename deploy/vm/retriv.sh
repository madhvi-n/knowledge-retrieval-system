#!/usr/bin/env bash
# Release helper for the Retriv stack on the shared VM. Lives in the folder you deploy into and touches only this project's
# own Compose project (COMPOSE_PROJECT_NAME, default retriv); it never looks at, stops or restarts any other app on the machine.
#
#   retriv.sh deploy <release-dir>   build and start that release; go back to the previous one if it is not healthy
#   retriv.sh rollback               start the previous release again (data is kept)
#   retriv.sh backup                 dump the database and archive the uploaded files into backups/ (mode 600, last 7 kept),
#                                    then copy them to Blob storage when BACKUP_BLOB_URL is set in .env
#   retriv.sh restore <backup> --yes put a backup back (database and files together); the stack is stopped meanwhile
#   retriv.sh prune                  remove this project's images that no release uses (nothing of other apps)
#   retriv.sh status                 which release is current, what runs, and whether the API reports ready
#
# Every deploy that follows a previous release takes a backup first (set SKIP_BACKUP=1 to skip it, not recommended).
# With KEY_VAULT_URL in .env, a deploy first rewrites the secrets in .env from Key Vault (retriv-secrets.sh).

# A release is a folder under releases/ holding the code at one commit. `current` and `previous` record which.
set -euo pipefail
umask 077 # everything this script creates (backups, state, the .env) is readable by its owner only

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE="$ROOT/state"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-300}"
WORKER_SETTLE="${WORKER_SETTLE:-5}" # seconds to let the worker prove it does not crash before calling a release good
BACKUP_DIR="${BACKUP_DIR:-$ROOT/backups}"
KEEP_BACKUPS="${KEEP_BACKUPS:-7}"
# The Compose project name: from the environment, else from the .env (a VM set up earlier keeps its name), else `retriv`.
if [ -z "${COMPOSE_PROJECT_NAME:-}" ]; then
  COMPOSE_PROJECT_NAME="$(sed -n 's/^COMPOSE_PROJECT_NAME=//p' "$ROOT/.env" "$ROOT/deploy/vm/.env" 2>/dev/null | head -n 1 | tr -d '"' || true)"
fi
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-retriv}"
mkdir -p "$STATE"
exec 9>"$STATE/.lock"
flock -n 9 || { echo "another deploy or rollback is running" >&2; exit 1; }

# One setting from .env (the last line wins, quotes dropped); empty when it is not there.
env_value() { sed -n "s/^$1=//p" "$ROOT/.env" 2>/dev/null | tail -n 1 | tr -d '"'; }
read_state() { if [ -s "$STATE/$1" ]; then cat "$STATE/$1"; fi; }
write_state() { printf '%s\n' "$2" >"$STATE/$1.tmp" && mv "$STATE/$1.tmp" "$STATE/$1"; }
# A release from the GitHub Actions deploy has a release.env naming the images CI built; one from the laptop set-up
# has none and is built here.
compose() {
  local args=(--env-file "$ROOT/.env")
  [ -f "$1/release.env" ] && args+=(--env-file "$1/release.env")
  (cd "$1/deploy/vm" 2>/dev/null || cd "$1" && sudo docker compose "${args[@]}" "${@:2}")
}

wait_healthy() {
  local release="$1" deadline=$((SECONDS + HEALTH_TIMEOUT)) id status
  while [ "$SECONDS" -lt "$deadline" ]; do
    id="$(compose "$release" ps -q api 2>/dev/null || true)"
    if [ -n "$id" ]; then
      status="$(sudo docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null || echo missing)"
      case "$status" in
        healthy) api_ready "$release" && sleep "$WORKER_SETTLE" && worker_running "$release" && return 0 ;; # the worker must stay up too
        unhealthy | exited | dead) return 1 ;;
      esac
    fi
    sleep 3
  done
  return 1
}

# Ready means the API answers /api/health/ready, which asks Postgres and Redis (the container health check asks the same).
api_ready() { compose "$1" exec -T api python -c "import urllib.request as u; u.urlopen('http://localhost:8000/api/health/ready', timeout=5)" >/dev/null 2>&1; }
worker_running() {
  local id
  id="$(compose "$1" ps -q worker 2>/dev/null || true)"
  [ -n "$id" ] && [ "$(sudo docker inspect -f '{{.State.Status}}' "$id" 2>/dev/null)" = running ]
}

# A backup is two files with one timestamp: <stamp>.dump (pg_dump custom format) and <stamp>.appdata.tar (uploaded files and
# the local search index, the `appdata` volume). They belong together: restore both or neither. Both are mode 600.
backup() {
  local release stamp base
  release="$(read_state current)"
  [ -n "$release" ] && [ -d "$release" ] || { echo "nothing is deployed yet, so there is nothing to back up" >&2; return 1; }
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  base="$BACKUP_DIR/retriv-$stamp"
  (umask 077 && mkdir -p "$BACKUP_DIR") && chmod 700 "$BACKUP_DIR"
  if ! { (umask 077 && compose "$release" exec -T postgres pg_dump -U retriv -Fc retriv >"$base.dump.partial") &&
    compose "$release" exec -T postgres pg_restore --list <"$base.dump.partial" >/dev/null &&
    (umask 077 && compose "$release" exec -T api tar -cf - -C /data . >"$base.appdata.tar.partial") &&
    [ -s "$base.appdata.tar.partial" ]; }; then
    rm -f "$base.dump.partial" "$base.appdata.tar.partial"
    echo "backup failed" >&2
    return 1
  fi
  mv "$base.dump.partial" "$base.dump" && mv "$base.appdata.tar.partial" "$base.appdata.tar"
  chmod 600 "$base.dump" "$base.appdata.tar"
  # Keep the newest KEEP_BACKUPS; the stamp sorts by time. (|| true: nothing to delete is not an error.)
  { printf '%s\n' "$BACKUP_DIR"/retriv-*.dump | sort -r | tail -n +"$((KEEP_BACKUPS + 1))" | while read -r old; do rm -f "$old" "${old%.dump}.appdata.tar"; done; } || true
  printf '%s\tbackup\t%s\tok\n' "$(date -u +%FT%TZ)" "$(basename "$base")" >>"$STATE/history.log"
  echo "backed up to $base.dump and $base.appdata.tar"
  # The copy off the VM is best effort: the local backup exists, so a failed upload is reported (in history.log and the
  # cron log) but does not stop a deploy.
  if [ -n "$(env_value BACKUP_BLOB_URL)" ]; then
    if upload_backup "$base.dump" "$base.appdata.tar"; then
      printf '%s\tupload\t%s\tok\n' "$(date -u +%FT%TZ)" "$(basename "$base")" >>"$STATE/history.log"
      echo "copied to $(env_value BACKUP_BLOB_URL)"
    else
      printf '%s\tupload\t%s\tfailed\n' "$(date -u +%FT%TZ)" "$(basename "$base")" >>"$STATE/history.log"
      echo "WARNING: the backup was NOT copied to Blob storage; it is only on this VM" >&2
    fi
  fi
}

# Copy a backup's files to the Blob container in BACKUP_BLOB_URL (https://<account>.blob.core.windows.net/<container>),
# signed in as the VM's managed identity, which needs "Storage Blob Data Contributor" on that container. Streams each file.
# The token goes to curl on stdin, not on its command line, where other users of this shared VM could read it (ps).
upload_backup() {
  local url tok f
  url="$(env_value BACKUP_BLOB_URL)"; url="${url%/}"
  [[ "$url" =~ ^https://[a-z0-9]+\.blob\.core\.windows\.net/[a-z0-9-]+$ ]] || { echo "BACKUP_BLOB_URL is not a blob container address" >&2; return 1; }
  tok="$(curl -sf -H Metadata:true 'http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https://storage.azure.com' | jq -er .access_token)" ||
    { echo "the VM's identity gave no storage token" >&2; return 1; }
  for f in "$@"; do
    printf 'header = "Authorization: Bearer %s"\n' "$tok" |
      curl -sf -K - -T "$f" -H "x-ms-version: 2023-11-03" -H "x-ms-blob-type: BlockBlob" -o /dev/null "$url/$(basename "$f")" ||
      { echo "could not upload $(basename "$f") to $url" >&2; return 1; }
  done
}

# Put a backup back. Stops the API and worker, replaces the database contents and the appdata volume, starts them again.
restore() {
  local name="${1:-}" base release
  [ -n "$name" ] && [ "${2:-}" = "--yes" ] || { echo "usage: retriv.sh restore <backup name or path> --yes   (replaces ALL current data)" >&2; return 2; }
  case "$name" in */*) base="$name" ;; *) base="$BACKUP_DIR/$name" ;; esac
  base="${base%.dump}"; base="${base%.appdata.tar}"
  [ -f "$base.dump" ] && [ -f "$base.appdata.tar" ] || { echo "need both $base.dump and $base.appdata.tar" >&2; return 1; }
  release="$(read_state current)"
  [ -n "$release" ] && [ -d "$release" ] || { echo "nothing is deployed; deploy a release first, then restore" >&2; return 1; }
  compose "$release" exec -T postgres pg_restore --list <"$base.dump" >/dev/null || { echo "the dump is not readable" >&2; return 1; }
  compose "$release" stop api worker
  compose "$release" up -d postgres redis
  compose "$release" exec -T postgres pg_restore -U retriv -d retriv --clean --if-exists --no-owner <"$base.dump"
  compose "$release" run --rm --no-deps -T api sh -c 'find /data -mindepth 1 -delete && tar -xf - -C /data' <"$base.appdata.tar"
  compose "$release" up -d api worker
  wait_healthy "$release" || { echo "restored, but the API is not healthy" >&2; return 1; }
  printf '%s\trestore\t%s\tok\n' "$(date -u +%FT%TZ)" "$(basename "$base")" >>"$STATE/history.log"
  echo "restored $(basename "$base")"
}

# One settings file serves every release: the first time, adopt the one the Playwright set-up wrote beside the code.
# Redis and the app's own database login have passwords; a .env from before they existed gets generated ones (written
# privately, never printed).
start() {
  if [ ! -f "$ROOT/.env" ] && [ -f "$ROOT/deploy/vm/.env" ]; then cp -p "$ROOT/deploy/vm/.env" "$ROOT/.env"; fi
  chmod 600 "$ROOT/.env" # whatever mode an older set-up left it with
  local name
  for name in REDIS_PASSWORD RUNTIME_DB_PASSWORD; do
    if ! grep -q "^$name=." "$ROOT/.env"; then
      printf '%s=%s\n' "$name" "$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')" >>"$ROOT/.env"
    fi
  done
  ln -sf "$ROOT/.env" "$1/deploy/vm/.env"
  # The OpenTelemetry collector runs only when there is somewhere to send to; a release without it in its Compose file
  # (one from before it existed) cannot start it either.
  local services=(api worker web postgres redis)
  if [ -n "$(env_value APPLICATIONINSIGHTS_CONNECTION_STRING)" ] && [ -f "$1/deploy/vm/otel-collector.yaml" ]; then
    services+=(otel-collector)
  fi
  if [ -f "$1/release.env" ]; then
    compose "$1" pull --quiet api web  # the worker uses the API image
    compose "$1" up -d --remove-orphans "${services[@]}"
  else
    compose "$1" up -d --build --remove-orphans "${services[@]}"
  fi
  # A reverse proxy owned by another app on the machine (for example the Caddy that holds ports 80 and 443) reaches the
  # web container by name over a Docker network it shares with it, named by PROXY_NETWORK in .env. Recreating the
  # container drops it from every network the Compose file does not name, so join that one again after each start.
  local proxy_net id
  proxy_net="$(sed -n 's/^PROXY_NETWORK=//p' "$ROOT/.env" | tail -n 1 | tr -d '"')"
  if [ -n "$proxy_net" ]; then
    id="$(compose "$1" ps -q web)"
    sudo docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}' "$id" | grep -qxF "$proxy_net" ||
      sudo docker network connect "$proxy_net" "$id"
  fi
}

case "${1:-status}" in
  deploy)
    new="${2:?usage: retriv.sh deploy <release-dir>}"
    [ -f "$new/deploy/vm/docker-compose.yml" ] || { echo "$new is not a release" >&2; exit 1; }
    [ -f "$ROOT/.env" ] || [ -f "$ROOT/deploy/vm/.env" ] || { echo "no .env: run the Playwright set-up first" >&2; exit 1; }
    current="$(read_state current)"
    # Secrets from Key Vault, before anything else changes: a failed lookup stops here with .env untouched.
    if [ -n "$(env_value KEY_VAULT_URL)" ]; then
      KEY_VAULT_URL="$(env_value KEY_VAULT_URL)" bash "$new/deploy/vm/retriv-secrets.sh" "$ROOT/.env" ||
        { echo "not deploying: could not read the secrets from Key Vault" >&2; exit 1; }
    fi
    # A release after a previous one may migrate the database: keep a copy to go back to (D4 in docs/security/).
    if [ -n "$current" ] && [ "${SKIP_BACKUP:-0}" != 1 ]; then
      backup || { echo "not deploying without a backup (SKIP_BACKUP=1 overrides)" >&2; exit 1; }
    fi
    if start "$new" && wait_healthy "$new"; then
      [ -n "$current" ] && [ "$current" != "$new" ] && write_state previous "$current"
      write_state current "$new"
      printf '%s\tdeploy\t%s\tok\n' "$(date -u +%FT%TZ)" "$(basename "$new")" >>"$STATE/history.log"
      { ls -1dt "$ROOT"/releases/* | tail -n +6 | grep -vxF -e "$new" -e "$current" | xargs -r rm -rf; } || true  # keep the last five
      echo "deployed $(basename "$new")"
    else
      compose "$new" logs --no-color --tail 60 api >&2 || true
      printf '%s\tdeploy\t%s\tfailed\n' "$(date -u +%FT%TZ)" "$(basename "$new")" >>"$STATE/history.log"
      if [ -n "$current" ] && [ -d "$current" ]; then
        echo "not healthy; going back to $(basename "$current")" >&2
        start "$current" && wait_healthy "$current" || echo "the previous release did not come back healthy either" >&2
      fi
      exit 1
    fi ;;
  rollback)
    prev="$(read_state previous)"
    [ -n "$prev" ] && [ -d "$prev" ] || { echo "no previous release to go back to" >&2; exit 1; }
    cur="$(read_state current)"
    start "$prev" && wait_healthy "$prev" || { echo "the previous release is not healthy" >&2; exit 1; }
    write_state current "$prev"; write_state previous "$cur"
    printf '%s\trollback\t%s\tok\n' "$(date -u +%FT%TZ)" "$(basename "$prev")" >>"$STATE/history.log"
    echo "rolled back to $(basename "$prev")" ;;
  backup) backup ;;
  prune)
    # Only this project's dangling images (label com.docker.compose.project), never another app's. The build cache is
    # shared by everything on the host, so it is left alone; releases from the pipeline are pulled, not built.
    sudo docker image prune -f --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME"
    sudo docker system df ;;
  restore) shift; restore "$@" ;;
  status)
    echo "current:  $(read_state current)"; echo "previous: $(read_state previous)"
    if [ -n "$(read_state current)" ] && [ -d "$(read_state current)" ]; then
      if api_ready "$(read_state current)"; then echo "ready:    yes (database and Redis answer)"; else echo "ready:    NO"; fi
    fi
    tail -n 5 "$STATE/history.log" 2>/dev/null || true
    sudo docker ps --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" --format '{{.Names}}\t{{.Status}}' ;;
  *) echo "usage: retriv.sh deploy <release-dir> | rollback | backup | restore <backup> --yes | prune | status" >&2; exit 2 ;;
esac
