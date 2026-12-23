"""deploy/vm/retriv.sh run for real against stand-ins for `docker`, `sudo` and `flock` that log their calls."""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "deploy" / "vm" / "retriv.sh"
SECRETS_SCRIPT = SCRIPT.with_name("retriv-secrets.sh")

DOCKER = r"""#!/usr/bin/env bash
args="$*"
echo "$args" >>"$STUB_LOG"
echo "project:$COMPOSE_PROJECT_NAME" >>"$STUB_LOG"
case "$args" in
  *"ps -q "*) echo cid ;;
  "inspect -f {{.State.Status}}"*) echo "${WORKER_STATE:-running}" ;;
  "inspect -f {{range"*) printf '%s\n' ${WEB_NETWORKS:-project_front} ;;
  inspect*) echo healthy ;;
  *pg_dump*) [ -n "${FAIL_DUMP:-}" ] && exit 1; echo DUMPDATA ;;
  *"pg_restore --list"*) cat >/dev/null ;;
  *"pg_restore -U"*) echo "restored-dump:$(cat)" >>"$STUB_LOG" ;;
  *"tar -cf"*) echo TARDATA ;;
  *"tar -xf"*) echo "restored-files:$(cat)" >>"$STUB_LOG" ;;
esac
exit 0
"""


# Stands in for the VM's identity endpoint, Key Vault and Blob storage. Logs its arguments, and what came on stdin (the
# Authorization header, which must never be an argument), as one line per call.
CURL = r"""#!/usr/bin/env bash
args="$*"
input=""
[[ " $args " == *" -K - "* ]] && input="$(cat)"
echo "curl $args stdin:${input//$'\n'/ }" >>"$STUB_LOG"
case "$args" in
  *169.254.169.254*) [ -n "${FAIL_TOKEN:-}" ] && exit 22; echo '{"access_token":"tok-123"}' ;;
  *"-T "*) [ -n "${FAIL_UPLOAD:-}" ] && exit 22; true ;;
  *.vault.azure.net/secrets/*)
    name="${args##*/secrets/}"; name="${name%%\?*}"
    [ "$name" = "${FAIL_SECRET:-}" ] && exit 22
    printf '{"value":"v-%s"}' "$name" ;;
esac
exit 0
"""


@pytest.fixture
def vm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder laid out like ~/<folder> on the VM, with fake binaries first on PATH."""
    root = tmp_path / "folder"
    root.mkdir()
    shutil.copy(SCRIPT, root / "retriv.sh")
    (root / ".env").write_text("POSTGRES_PASSWORD=x\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {"docker": DOCKER, "curl": CURL, "sudo": '#!/bin/sh\nexec "$@"\n', "flock": "#!/bin/sh\nexit 0\n"}
    for name, body in stubs.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("WORKER_SETTLE", "0")
    monkeypatch.setenv("STUB_LOG", str(tmp_path / "docker.log"))
    return root


def release(root: Path, name: str) -> Path:
    path = root / "releases" / name
    (path / "deploy" / "vm").mkdir(parents=True)
    (path / "deploy" / "vm" / "docker-compose.yml").write_text("services: {}\n")
    shutil.copy(SECRETS_SCRIPT, path / "deploy" / "vm" / "retriv-secrets.sh")
    (path / "deploy" / "vm" / "otel-collector.yaml").write_text("receivers: {}\n")
    return path


def run(root: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(root / "retriv.sh"), *args], capture_output=True, text=True, env={**os.environ, **env}
    )


def log(root: Path) -> list[str]:
    path = root.parent / "docker.log"
    return path.read_text().splitlines() if path.exists() else []


def test_the_first_release_has_nothing_to_back_up_and_the_second_is_backed_up_first(vm: Path) -> None:
    one, two = release(vm, "one"), release(vm, "two")
    first = run(vm, "deploy", str(one))
    assert first.returncode == 0, first.stderr  # also: a deploy with few releases must not report failure
    assert not any("pg_dump" in line for line in log(vm))
    second = run(vm, "deploy", str(two))
    assert second.returncode == 0, second.stderr
    calls = log(vm)
    dump = next(i for i, line in enumerate(calls) if "pg_dump" in line)
    up = [i for i, line in enumerate(calls) if " up -d" in line]
    assert dump < up[-1] and dump > up[0]  # dumped after the first release started, before the second one did
    assert len(list((vm / "backups").glob("*.dump"))) == 1


def test_a_deploy_stops_when_the_backup_fails(vm: Path) -> None:
    run(vm, "deploy", str(release(vm, "one")))
    before = [line for line in log(vm) if " up -d" in line]
    result = run(vm, "deploy", str(release(vm, "two")), FAIL_DUMP="1")
    assert result.returncode == 1 and "not deploying without a backup" in result.stderr
    assert [line for line in log(vm) if " up -d" in line] == before  # nothing new was started
    assert list((vm / "backups").glob("*")) == []  # no half-written files left behind
    assert run(vm, "status").stdout.count(str(vm / "releases" / "one")) >= 1  # still on the first release


def test_backup_writes_private_files_and_keeps_the_last_seven(vm: Path) -> None:
    run(vm, "deploy", str(release(vm, "one")))
    backups = vm / "backups"
    backups.mkdir()
    for day in range(1, 10):  # nine older backups
        for suffix in (".dump", ".appdata.tar"):
            (backups / f"retriv-2026010{day}T000000Z{suffix}").write_text("old")
    result = run(vm, "backup")
    assert result.returncode == 0, result.stderr
    dumps = sorted(backups.glob("*.dump"))
    assert len(dumps) == 7 and len(list(backups.glob("*.appdata.tar"))) == 7
    assert "retriv-20260101T000000Z.dump" not in {d.name for d in dumps}  # the oldest went first
    newest = dumps[-1]
    assert newest.read_text().strip() == "DUMPDATA"
    assert newest.with_suffix(".appdata.tar").read_text().strip() == "TARDATA"
    for path in (newest, newest.with_suffix(".appdata.tar")):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(backups.stat().st_mode) == 0o700


def test_backup_with_nothing_deployed_says_so(vm: Path) -> None:
    result = run(vm, "backup")
    assert result.returncode == 1 and "nothing is deployed" in result.stderr


def test_restore_needs_explicit_confirmation_and_puts_back_both_parts(vm: Path) -> None:
    run(vm, "deploy", str(release(vm, "one")))
    run(vm, "backup")
    name = next((vm / "backups").glob("*.dump")).name
    assert run(vm, "restore", name).returncode == 2  # no --yes: refuses
    assert not any("restored-" in line for line in log(vm))
    result = run(vm, "restore", name, "--yes")
    assert result.returncode == 0, result.stderr
    calls = log(vm)
    assert "restored-dump:DUMPDATA" in calls and "restored-files:TARDATA" in calls
    stop = next(i for i, line in enumerate(calls) if " stop api worker" in line)
    assert stop < calls.index("restored-dump:DUMPDATA")  # the API and worker are stopped while data is replaced


def test_restore_refuses_a_backup_with_a_missing_half(vm: Path) -> None:
    run(vm, "deploy", str(release(vm, "one")))
    (vm / "backups").mkdir()
    (vm / "backups" / "retriv-x.dump").write_text("d")
    result = run(vm, "restore", "retriv-x", "--yes")
    assert result.returncode == 1 and "need both" in result.stderr


def test_a_release_whose_worker_is_not_running_is_not_good(vm: Path) -> None:
    result = run(vm, "deploy", str(release(vm, "one")), WORKER_STATE="restarting", HEALTH_TIMEOUT="2")
    assert result.returncode == 1
    assert not (vm / "state" / "current").exists()  # never marked as the current release


def test_deploy_waits_for_the_ready_route_and_status_reports_it(vm: Path) -> None:
    assert run(vm, "deploy", str(release(vm, "one"))).returncode == 0
    assert any("/api/health/ready" in line for line in log(vm))  # asked the API itself, not only the container
    assert "ready:    yes" in run(vm, "status").stdout


def _value(env: str, name: str) -> str:
    lines = [line for line in env.splitlines() if line.startswith(f"{name}=")]
    assert len(lines) == 1, f"{name} appears {len(lines)} times"
    return lines[0].split("=", 1)[1]


def test_missing_passwords_are_generated_privately_and_once(vm: Path) -> None:
    run(vm, "deploy", str(release(vm, "one")))
    env = (vm / ".env").read_text()
    redis, runtime = _value(env, "REDIS_PASSWORD"), _value(env, "RUNTIME_DB_PASSWORD")
    assert len(redis) == 48 and len(runtime) == 48 and redis != runtime
    assert _value(env, "POSTGRES_PASSWORD") == "x"  # an existing value is never touched
    run(vm, "deploy", str(release(vm, "two")))  # a second deploy keeps them
    assert (vm / ".env").read_text() == env


def test_everything_the_script_creates_is_private_to_its_owner(vm: Path) -> None:
    run(vm, "deploy", str(release(vm, "one")))
    run(vm, "deploy", str(release(vm, "two")))  # the second deploy takes a backup
    for path in [vm / ".env", vm / "state", vm / "backups", *(vm / "backups").glob("*"), *(vm / "state").glob("*")]:
        assert path.stat().st_mode & 0o077 == 0, f"{path.name} is readable by others"


def test_the_compose_project_is_neutral_by_default_and_follows_an_existing_env(vm: Path) -> None:
    run(vm, "deploy", str(release(vm, "one")))
    assert "project:retriv" in log(vm)
    assert not [line for line in log(vm) if line.startswith("project:") and line != "project:retriv"]


def test_an_existing_deployments_project_name_in_its_env_is_kept(vm: Path) -> None:
    (vm / ".env").write_text("POSTGRES_PASSWORD=x\nCOMPOSE_PROJECT_NAME=older-name\n")
    run(vm, "deploy", str(release(vm, "one")))
    assert "project:older-name" in log(vm) and "project:retriv" not in log(vm)


def test_the_environment_overrides_the_project_name(vm: Path) -> None:
    (vm / ".env").write_text("POSTGRES_PASSWORD=x\nCOMPOSE_PROJECT_NAME=older-name\n")
    run(vm, "deploy", str(release(vm, "one")), COMPOSE_PROJECT_NAME="from-the-shell")
    assert "project:from-the-shell" in log(vm) and "project:older-name" not in log(vm)


def test_prune_only_touches_this_projects_images_never_the_shared_build_cache(vm: Path) -> None:
    result = run(vm, "prune")
    assert result.returncode == 0, result.stderr
    calls = " | ".join(log(vm))
    assert "image prune -f --filter label=com.docker.compose.project=retriv" in calls
    assert "builder prune" not in calls and "system prune" not in calls


def test_the_web_container_joins_the_proxy_network_again_after_a_start(vm: Path) -> None:
    # Another app's reverse proxy reaches the web container by name over PROXY_NETWORK; a recreated container left it.
    (vm / ".env").write_text("POSTGRES_PASSWORD=x\nPROXY_NETWORK=project_default\n")
    result = run(vm, "deploy", str(release(vm, "one")))
    assert result.returncode == 0, result.stderr
    assert "network connect project_default cid" in log(vm)


def test_a_web_container_already_on_the_proxy_network_is_left_alone(vm: Path) -> None:
    (vm / ".env").write_text("POSTGRES_PASSWORD=x\nPROXY_NETWORK=project_default\n")
    result = run(vm, "deploy", str(release(vm, "one")), WEB_NETWORKS="project_front project_default")
    assert result.returncode == 0, result.stderr
    assert not any("network connect" in line for line in log(vm))


def test_without_a_proxy_network_nothing_is_connected(vm: Path) -> None:
    result = run(vm, "deploy", str(release(vm, "one")))
    assert result.returncode == 0, result.stderr
    assert not any("network connect" in line or "Networks" in line for line in log(vm))


# ---------------------------------------------------------------- Azure: Key Vault, Blob backups, telemetry

BLOB = "https://acct.blob.core.windows.net/retriv-backups"
VAULT = "https://my-kv.vault.azure.net"


def test_backups_are_copied_to_blob_storage_with_the_token_kept_off_the_command_line(vm: Path) -> None:
    (vm / ".env").write_text(f"POSTGRES_PASSWORD=x\nBACKUP_BLOB_URL={BLOB}\n")
    run(vm, "deploy", str(release(vm, "one")))
    result = run(vm, "backup")
    assert result.returncode == 0, result.stderr
    uploads = [line for line in log(vm) if line.startswith("curl") and "-T " in line]
    names = sorted(line.split(f"{BLOB}/")[1].split()[0] for line in uploads)
    assert [n.split(".", 1)[1] for n in names] == ["appdata.tar", "dump"]
    for line in log(vm):
        if line.startswith("curl"):
            assert "tok-123" not in line.split("stdin:")[0]  # never an argument other users could read with ps
    assert all('"Authorization: Bearer tok-123"' in line for line in uploads)
    assert "\tupload\t" in (vm / "state" / "history.log").read_text()


def test_a_failed_upload_is_reported_but_the_local_backup_stands(vm: Path) -> None:
    (vm / ".env").write_text(f"POSTGRES_PASSWORD=x\nBACKUP_BLOB_URL={BLOB}\n")
    run(vm, "deploy", str(release(vm, "one")))
    result = run(vm, "backup", FAIL_UPLOAD="1")
    assert result.returncode == 0 and "NOT copied to Blob storage" in result.stderr
    assert len(list((vm / "backups").glob("*.dump"))) == 1
    assert "upload\t" in (vm / "state" / "history.log").read_text().split("backup\t")[-1]
    assert "\tfailed" in (vm / "state" / "history.log").read_text().splitlines()[-1]


def test_without_a_blob_url_nothing_leaves_the_vm(vm: Path) -> None:
    run(vm, "deploy", str(release(vm, "one")))
    assert run(vm, "backup").returncode == 0
    assert not any(line.startswith("curl") for line in log(vm))


def test_a_deploy_writes_the_secrets_from_key_vault_into_env_first(vm: Path) -> None:
    (vm / ".env").write_text(f"POSTGRES_PASSWORD=old\nKEY_VAULT_URL={VAULT}\nPROXY_NETWORK=\nANSWER_PROVIDER=fake\n")
    result = run(vm, "deploy", str(release(vm, "one")))
    assert result.returncode == 0, result.stderr
    env = (vm / ".env").read_text().splitlines()
    assert "ANSWER_PROVIDER=fake" in env and f"KEY_VAULT_URL={VAULT}" in env  # other settings are kept
    assert "POSTGRES_PASSWORD=v-retriv-postgres-password" in env and "POSTGRES_PASSWORD=old" not in env
    assert "AZURE_OPENAI_KEY=v-aiservices-key" in env and "DOCUMENT_INTELLIGENCE_KEY=v-aiservices-key" in env
    assert "APPLICATIONINSIGHTS_CONNECTION_STRING=v-appinsights-connection-string" in env
    assert stat.S_IMODE((vm / ".env").stat().st_mode) == 0o600
    calls = log(vm)
    last_secret = max(i for i, line in enumerate(calls) if "/secrets/" in line)
    assert last_secret < next(i for i, line in enumerate(calls) if " up -d" in line)
    assert not any("tok-123" in line.split("stdin:")[0] for line in calls if line.startswith("curl"))


def test_one_missing_secret_stops_the_deploy_and_leaves_env_alone(vm: Path) -> None:
    before = f"POSTGRES_PASSWORD=old\nKEY_VAULT_URL={VAULT}\n"
    (vm / ".env").write_text(before)
    result = run(vm, "deploy", str(release(vm, "one")), FAIL_SECRET="aiservices-key")
    assert result.returncode == 1 and "could not read the secrets from Key Vault" in result.stderr
    assert (vm / ".env").read_text() == before
    assert not any(" up -d" in line for line in log(vm))
    assert [p.name for p in vm.iterdir() if p.name.startswith(".env.")] == []  # no temporary file left behind


def test_the_telemetry_collector_starts_only_when_there_is_somewhere_to_send(vm: Path) -> None:
    run(vm, "deploy", str(release(vm, "one")))
    assert not any("otel-collector" in line for line in log(vm) if " up -d" in line)
    (vm / ".env").write_text("POSTGRES_PASSWORD=x\nAPPLICATIONINSIGHTS_CONNECTION_STRING=InstrumentationKey=abc\n")
    run(vm, "deploy", str(release(vm, "two")))
    assert [line for line in log(vm) if " up -d" in line][-1].endswith("redis otel-collector")
