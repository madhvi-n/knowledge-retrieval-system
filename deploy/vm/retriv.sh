#!/usr/bin/env bash
# Release helper for the Retriv stack on the shared VM. Lives in ~/retriv and touches only this project's
# own Compose project (retriv); it never looks at, stops or restarts any other app on the machine.
#
#   retriv.sh deploy <release-dir>   build and start that release; go back to the previous one if it is not healthy
#   retriv.sh rollback               start the previous release again (data is kept)
#   retriv.sh status
#
# A release is a folder under releases/ holding the code at one commit. `current` and `previous` record which.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE="$ROOT/state"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-300}"
export COMPOSE_PROJECT_NAME=retriv
mkdir -p "$STATE"
exec 9>"$STATE/.lock"
flock -n 9 || { echo "another deploy or rollback is running" >&2; exit 1; }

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
      case "$status" in healthy) return 0 ;; unhealthy | exited | dead) return 1 ;; esac
    fi
    sleep 3
  done
  return 1
}

# One settings file serves every release: the first time, adopt the one the Playwright set-up wrote beside the code.
start() {
  if [ ! -f "$ROOT/.env" ] && [ -f "$ROOT/deploy/vm/.env" ]; then cp -p "$ROOT/deploy/vm/.env" "$ROOT/.env"; fi
  ln -sf "$ROOT/.env" "$1/deploy/vm/.env"
  if [ -f "$1/release.env" ]; then
    compose "$1" pull --quiet api web  # the worker uses the API image
    compose "$1" up -d --remove-orphans api worker web postgres redis
  else
    compose "$1" up -d --build --remove-orphans api worker web postgres redis
  fi
}

case "${1:-status}" in
  deploy)
    new="${2:?usage: retriv.sh deploy <release-dir>}"
    [ -f "$new/deploy/vm/docker-compose.yml" ] || { echo "$new is not a release" >&2; exit 1; }
    [ -f "$ROOT/.env" ] || [ -f "$ROOT/deploy/vm/.env" ] || { echo "no .env: run the Playwright set-up first" >&2; exit 1; }
    current="$(read_state current)"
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
  status)
    echo "current:  $(read_state current)"; echo "previous: $(read_state previous)"
    tail -n 5 "$STATE/history.log" 2>/dev/null || true
    sudo docker ps --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" --format '{{.Names}}\t{{.Status}}' ;;
  *) echo "usage: retriv.sh deploy <release-dir> | rollback | status" >&2; exit 2 ;;
esac
