"""Static checks on the deployment files: what nginx forwards, how big an upload it accepts, who the API trusts."""

import asyncio
import re
from pathlib import Path
from typing import Any

import yaml
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from api.config import Settings

ROOT = Path(__file__).parents[2]
NGINX = (ROOT / "web" / "nginx.conf").read_text()
VM_COMPOSE = (ROOT / "deploy" / "vm" / "docker-compose.yml").read_text()


def _megabytes(size: str) -> float:
    match = re.fullmatch(r"(\d+)([kmg])", size.lower())
    assert match, size
    return int(match[1]) * {"k": 1 / 1024, "m": 1.0, "g": 1024.0}[match[2]]


def test_nginx_overwrites_x_forwarded_for_with_the_address_it_saw() -> None:
    # Never pass the browser's own header on: that lets a client choose the address the API records.
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in NGINX
    assert "$proxy_add_x_forwarded_for" not in NGINX and "$http_x_forwarded_for" not in NGINX


def test_nginx_believes_forwarded_headers_only_from_the_configured_proxy() -> None:
    assert "set_real_ip_from ${TRUSTED_PROXY};" in NGINX
    assert "real_ip_header X-Forwarded-For;" in NGINX
    assert "proxy_set_header X-Forwarded-Proto $forwarded_proto;" in NGINX
    assert "proxy_set_header X-Forwarded-Host $http_host;" in NGINX
    assert "TRUSTED_PROXY=127.0.0.1" in (ROOT / "web" / "Dockerfile").read_text()  # a safe default: no proxy trusted


def test_nginx_accepts_a_full_upload_request() -> None:
    limit = re.search(r"client_max_body_size\s+(\w+);", NGINX)
    assert limit, "client_max_body_size must be set: nginx's default is 1 MB"
    settings = Settings()
    assert _megabytes(limit[1]) > settings.max_upload_mb * settings.max_files_per_upload  # room for form overhead


def test_the_api_trusts_forwarded_headers_only_from_the_docker_networks() -> None:
    assert "forwarded-allow-ips='*'" not in VM_COMPOSE
    assert "--forwarded-allow-ips" in VM_COMPOSE


def test_uvicorn_uses_the_forwarded_address_only_when_the_peer_is_trusted() -> None:
    seen: list[tuple[str, int]] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        seen.append(scope["client"])

    async def run(peer: str) -> None:
        middleware = ProxyHeadersMiddleware(app, trusted_hosts="172.16.0.0/12,10.0.0.0/8,192.168.0.0/16")
        scope = {"type": "http", "client": (peer, 5000), "headers": [(b"x-forwarded-for", b"203.0.113.7")]}
        await middleware(scope, None, None)  # type: ignore[arg-type]

    asyncio.run(run("172.19.0.4"))  # nginx on a Docker network: its header is believed
    asyncio.run(run("198.51.100.9"))  # anyone else: the header is ignored
    assert [host for host, _ in seen] == ["203.0.113.7", "198.51.100.9"]


def _compose() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(VM_COMPOSE)
    return loaded


def test_every_container_is_locked_down_limited_and_has_rotated_logs() -> None:
    for name, service in _compose()["services"].items():
        assert service["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in service["security_opt"], name
        assert service["mem_limit"] and service["cpus"], name
        assert service["logging"] == {"driver": "json-file", "options": {"max-size": "10m", "max-file": "5"}}, name
        # migrate is a one-off: it runs to completion on every start and then stays exited
        assert service["restart"] == ("no" if name == "migrate" else "unless-stopped"), name


def test_only_the_api_reaches_redis_and_the_worker_reaches_only_postgres() -> None:
    compose = _compose()
    for network in ("back", "dbonly"):
        assert compose["networks"][network] == {"internal": True}  # no route out of the data networks
    members = {
        net: {name for name, svc in compose["services"].items() if net in svc.get("networks", [])}
        for net in ("front", "back", "dbonly", "egress")
    }
    assert members["back"] == {"api", "postgres", "redis"}
    assert members["dbonly"] == {"worker", "migrate", "postgres"}  # the worker opens untrusted files: no Redis for it
    assert members["egress"] == {"worker", "otel-collector"}
    assert compose["services"]["redis"]["networks"] == ["back"]
    for name in ("postgres", "redis"):
        assert "ports" not in compose["services"][name]
    assert compose["services"]["web"]["networks"] == ["front"]  # internet-facing: cannot see the data stores


def test_telemetry_has_its_own_internal_network_that_the_web_container_cannot_reach() -> None:
    compose = _compose()
    assert compose["networks"]["telemetry"] == {"internal": True}
    members = {name for name, svc in compose["services"].items() if "telemetry" in svc.get("networks", [])}
    assert members == {"api", "worker", "otel-collector"}
    collector = compose["services"]["otel-collector"]
    assert collector["networks"] == ["telemetry", "egress"]
    assert "env_file" not in collector and list(collector["environment"]) == ["APPLICATIONINSIGHTS_CONNECTION_STRING"]
    assert collector["read_only"] is True and "ports" not in collector
    config = yaml.safe_load((ROOT / "deploy" / "vm" / "otel-collector.yaml").read_text())
    assert config["service"]["pipelines"]["traces"]["exporters"] == ["azuremonitor"]


def test_every_file_the_vm_stack_needs_travels_with_a_release() -> None:
    deploy = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()
    for name in ("docker-compose.yml", "Caddyfile", "retriv.sh", "retriv-secrets.sh", "otel-collector.yaml"):
        assert f"deploy/vm/{name}" in deploy, name


def test_the_app_never_holds_the_database_owners_password() -> None:
    services = _compose()["services"]
    owner = "postgresql+psycopg://retriv:"
    runtime = "postgresql+psycopg://retriv_app:${RUNTIME_DB_PASSWORD"
    assert services["migrate"]["environment"]["DATABASE_URL"].startswith(owner)
    assert "env_file" not in services["migrate"]  # none of the app's other secrets either
    for name in ("api", "worker"):
        env = services[name]["environment"]
        assert env["DATABASE_URL"].startswith(runtime), name
        assert env["POSTGRES_PASSWORD"] == "", name  # `environment` beats env_file: the owner's password is blanked
    assert services["api"]["depends_on"]["migrate"] == {"condition": "service_completed_successfully"}
    assert "db.migrate" not in services["api"]["command"]  # migrating is the migrate service's job now


def test_the_worker_gets_no_redis_address_or_password() -> None:
    env = _compose()["services"]["worker"]["environment"]
    assert env["REDIS_PASSWORD"] == "" and "@" not in env["REDIS_URL"]


def test_redis_needs_a_password_and_nothing_connects_without_it() -> None:
    redis = _compose()["services"]["redis"]
    assert "--requirepass" in redis["command"] and "$$REDIS_PASSWORD" in redis["command"]
    assert redis["environment"]["REDISCLI_AUTH"].startswith("${REDIS_PASSWORD:?")  # the health check authenticates
    assert _compose()["services"]["api"]["environment"]["REDIS_URL"].startswith("redis://:${REDIS_PASSWORD")


def test_the_api_is_healthy_only_when_it_is_ready_and_the_root_file_systems_are_read_only() -> None:
    services = _compose()["services"]
    assert "/api/health/ready" in services["api"]["healthcheck"]["test"][-1]
    for name in ("api", "worker", "web", "postgres", "redis"):
        assert services[name]["read_only"] is True, name
    assert "/tmp" in services["worker"]["tmpfs"]  # uploads are unpacked there


def test_every_base_image_is_pinned_by_digest() -> None:
    """A tag can move under us (the image that was scanned is then not the image that runs); a digest cannot."""
    refs = [
        *re.findall(r"^FROM (\S+)", (ROOT / "Dockerfile").read_text(), re.M),
        *re.findall(r"^FROM (\S+)", (ROOT / "web" / "Dockerfile").read_text(), re.M),
        *(s["image"] for s in _compose()["services"].values() if "${" not in s["image"]),
    ]
    assert len(refs) >= 6
    unpinned = [r for r in refs if not re.search(r"@sha256:[0-9a-f]{64}$", r)]
    assert not unpinned, unpinned


def test_a_release_is_titled_with_its_tag_alone() -> None:
    for name in ("deploy.yml", "release.yml"):
        workflow = (ROOT / ".github" / "workflows" / name).read_text()
        titles = re.findall(r'--title "([^"]*)"', workflow)
        assert titles and set(titles) == {"$TAG"}, name  # v0.2.0, not "Retriv 0.2.0"
