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


def test_the_compose_file_is_valid_yaml() -> None:
    assert "services" in yaml.safe_load(VM_COMPOSE)
