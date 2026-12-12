"""The rollback and smoke scripts, run for real against a fake `az` that records what it is asked to do."""

import http.server
import json
import os
import stat
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import rollback  # noqa: E402
import smoke  # noqa: E402


def rev(name: str, created: str, *, weight: int = 0, active: bool = True) -> dict[str, Any]:
    return {"name": name, "properties": {"createdTime": created, "active": active, "trafficWeight": weight}}


def test_the_previous_revision_is_the_newest_active_one_before_the_current() -> None:
    revs = [rev("r1", "2026-01-01"), rev("r2", "2026-01-02", active=False), rev("r3", "2026-01-03", weight=100)]
    assert rollback.current_revision(revs) == "r3"
    assert rollback.previous_revision(revs, "r3") == "r1"  # r2 was switched off, so it is skipped
    assert rollback.previous_revision(revs, "r1") is None
    assert rollback.previous_revision(revs, "missing") is None


def test_the_current_revision_is_the_one_with_the_traffic_even_if_a_newer_one_exists() -> None:
    revs = [rev("r1", "2026-01-01"), rev("r2", "2026-01-02", weight=100), rev("r3", "2026-01-03")]
    assert rollback.current_revision(revs) == "r2"
    assert rollback.previous_revision(revs, "r2") == "r1"


def test_an_app_without_traffic_uses_its_newest_active_revision() -> None:
    revs = [rev("w1", "2026-01-01"), rev("w2", "2026-01-02")]
    assert rollback.current_revision(revs) == "w2"


@pytest.fixture
def fake_az(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An `az` that answers `revision list` from a JSON file and appends every other call to a log."""
    log, data = tmp_path / "calls.log", tmp_path / "revisions.json"
    script = tmp_path / "az"
    script.write_text(
        f"""#!{sys.executable}
import json, sys
args = [a for a in sys.argv[1:] if a not in ("--output", "json")]
if args[:3] == ["containerapp", "revision", "list"]:
    name = args[args.index("-n") + 1]
    print(json.dumps(json.load(open({str(data)!r}))[name]))
else:
    open({str(log)!r}, "a").write(" ".join(args) + "\\n")
    print("{{}}")
"""
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    return tmp_path


def write_revisions(folder: Path, data: dict[str, list[dict[str, Any]]]) -> None:
    (folder / "revisions.json").write_text(json.dumps(data))


def calls(folder: Path) -> list[str]:
    path = folder / "calls.log"
    return path.read_text().splitlines() if path.exists() else []


def test_rollback_shifts_traffic_and_swaps_the_worker_revision(
    fake_az: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    two = [rev("a-1", "2026-01-01"), rev("a-2", "2026-01-02", weight=100)]
    write_revisions(
        fake_az,
        {
            "retriv-staging-api": two,
            "retriv-staging-web": two,
            "retriv-staging-worker": [rev("w-1", "2026-01-01"), rev("w-2", "2026-01-02")],
        },
    )
    assert rollback.main(["rg-staging", "retriv-staging"]) == 0
    assert calls(fake_az) == [
        "containerapp ingress traffic set -n retriv-staging-api -g rg-staging --revision-weight a-1=100",
        "containerapp ingress traffic set -n retriv-staging-web -g rg-staging --revision-weight a-1=100",
        "containerapp revision activate -n retriv-staging-worker -g rg-staging --revision w-1",
        "containerapp revision deactivate -n retriv-staging-worker -g rg-staging --revision w-2",
    ]
    assert "a-2 -> a-1" in capsys.readouterr().out


def test_rollback_changes_nothing_when_any_app_has_nothing_to_go_back_to(fake_az: Path) -> None:
    one = [rev("only", "2026-01-01", weight=100)]
    two = [rev("a-1", "2026-01-01"), rev("a-2", "2026-01-02", weight=100)]
    write_revisions(fake_az, {"p-api": two, "p-web": one, "p-worker": two})
    with pytest.raises(SystemExit, match="p-web: there is no earlier active revision"):
        rollback.main(["rg", "p"])
    assert calls(fake_az) == []  # the api's shift was planned but never applied


def test_the_script_runs_as_a_command_and_explains_its_usage() -> None:
    r = subprocess.run([sys.executable, str(ROOT / "scripts/rollback.py")], capture_output=True, text=True)
    assert r.returncode == 2 and "resource-group" in r.stdout


class _Site(http.server.BaseHTTPRequestHandler):
    healthy = True

    def do_GET(self) -> None:  # noqa: N802
        routes = {
            "/api/health": (200 if self.healthy else 503, b'{"status":"ok"}'),
            "/": (200, b'<div id="root"></div>'),
            "/api/me": (401, b"{}"),
        }
        status, body = routes.get(self.path, (404, b""))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a: object) -> None:
        return None


@pytest.fixture
def site() -> Iterator[tuple[str, type[_Site]]]:
    handler = type("H", (_Site,), {})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", handler
    server.shutdown()


def test_smoke_passes_for_a_healthy_site(site: tuple[str, type[_Site]], capsys: pytest.CaptureFixture[str]) -> None:
    assert smoke.main([site[0], "--wait", "5"]) == 0
    assert "smoke: ok" in capsys.readouterr().out


def test_smoke_fails_when_the_api_never_reports_healthy(
    site: tuple[str, type[_Site]], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site[1].healthy = False
    monkeypatch.setattr(smoke.time, "sleep", lambda _s: None)
    assert smoke.main([site[0], "--wait", "0"]) == 1
    assert "did not answer 200" in capsys.readouterr().out


def test_smoke_fails_when_a_page_answers_without_a_sign_in(
    site: tuple[str, type[_Site]], capsys: pytest.CaptureFixture[str]
) -> None:
    original = smoke.fetch
    monkeypatch_fetch = lambda url: (200, b"{}") if url.endswith("/api/me") else original(url)  # noqa: E731
    smoke.fetch = monkeypatch_fetch  # type: ignore[assignment]
    try:
        assert smoke.main([site[0], "--wait", "5"]) == 1
    finally:
        smoke.fetch = original
    assert "expected 401" in capsys.readouterr().out
