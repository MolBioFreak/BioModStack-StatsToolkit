#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["pytest==9.1.1"]
# ///
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid

import pytest


ROOT = Path(__file__).resolve().parents[2]
NGINX_IMAGE = (
    "nginxinc/nginx-unprivileged:1.30.4-alpine3.24@sha256:"
    "dcea25a6593307a74b09e59a47f8695c4d56943750e45add532ae0bf8b24bfd6"
)
ALIASES = ("/api/v1", "/stats/api/v1", "/stats/embed/api/v1")


@dataclass(frozen=True)
class DisposableNginx:
    api_container: str
    web_container: str

    def request(self, method: str, target: str, body: bytes = b"") -> int:
        request = (
            f"{method} {target} HTTP/1.1\r\n"
            "Host: localhost\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii") + body
        completed: subprocess.CompletedProcess[bytes] | None = None
        for _ in range(3):
            completed = subprocess.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    self.api_container,
                    "nc",
                    "-w",
                    "3",
                    "127.0.0.1",
                    "18180",
                ],
                input=request,
                check=False,
                capture_output=True,
            )
            status_line = completed.stdout.split(b"\r\n", maxsplit=1)[0]
            match = re.fullmatch(rb"HTTP/1\.[01] ([0-9]{3})(?: .*)?", status_line)
            if match is not None:
                return int(match.group(1))
            time.sleep(0.1)
        assert completed is not None
        raise AssertionError(
            f"no HTTP status for {method} {target}: "
            f"stdout={completed.stdout!r} stderr={completed.stderr!r}"
        )

    def upstream_requests(self) -> int:
        # Nginx writes access records after finishing the response; allow the
        # disposable upstream to complete that write before sampling the file.
        time.sleep(0.05)
        completed = subprocess.run(
            [
                "docker",
                "exec",
                self.api_container,
                "sh",
                "-c",
                "test ! -f /tmp/api-access.log || wc -l < /tmp/api-access.log",
            ],
            check=True,
            text=True,
            capture_output=True,
        )
        return int(completed.stdout.strip() or "0")


def _run_container(arguments: list[str]) -> None:
    subprocess.run(
        ["docker", "run", "--detach", "--rm", *arguments],
        check=True,
        text=True,
        capture_output=True,
    )


@pytest.fixture(scope="module")
def disposable_nginx() -> Iterator[DisposableNginx]:
    suffix = uuid.uuid4().hex[:12]
    api_container = f"stats-nginx-admin-api-{suffix}"
    web_container = f"stats-nginx-admin-web-{suffix}"
    with tempfile.TemporaryDirectory(prefix="stats-nginx-admin-") as temporary:
        root = Path(temporary)
        root.chmod(0o755)
        stub_config = root / "api-stub.conf"
        stub_config.write_text(
            "server {\n"
            "    listen 127.0.0.1:18181;\n"
            "    access_log /tmp/api-access.log;\n"
            "    location / { return 418; }\n"
            "}\n",
            encoding="utf-8",
        )
        stub_config.chmod(0o644)
        static_root = root / "stats"
        static_root.mkdir(mode=0o755)
        (static_root / "index.html").write_text("STATIC_OK\n", encoding="utf-8")
        containers = DisposableNginx(api_container, web_container)
        try:
            _run_container(
                [
                    "--name",
                    api_container,
                    "--volume",
                    f"{stub_config}:/etc/nginx/conf.d/default.conf:ro",
                    NGINX_IMAGE,
                ]
            )
            _run_container(
                [
                    "--name",
                    web_container,
                    "--network",
                    f"container:{api_container}",
                    "--volume",
                    f"{ROOT / 'docker/stats-toolkit-web.nginx.conf'}:"
                    "/etc/nginx/conf.d/default.conf:ro",
                    "--volume",
                    f"{static_root}:/usr/share/nginx/html/stats:ro",
                    NGINX_IMAGE,
                ]
            )
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    if containers.request("GET", "/api/v1/capabilities") == 418:
                        break
                except AssertionError:
                    time.sleep(0.1)
            else:
                raise AssertionError("disposable Nginx did not become ready")
            yield containers
        finally:
            subprocess.run(
                ["docker", "rm", "--force", web_container, api_container],
                check=False,
                capture_output=True,
            )


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_private_admin_variants_fail_closed_without_upstream_contact(
    disposable_nginx: DisposableNginx,
    method: str,
) -> None:
    targets: list[str] = []
    for alias in ALIASES:
        targets.extend(
            [
                f"{alias}/admin",
                f"{alias}/admin/",
                f"{alias}/admin/reconcile",
                f"{alias}/admin/backups",
                f"{alias}/admin/reconcile?dry_run=true",
                f"{alias}/admin?probe=true",
                f"{alias}/admin//backups",
                f"/{alias}/admin/reconcile",
                f"{alias}/%61dmin/reconcile",
                f"{alias}/admin%2Freconcile",
                f"{alias}/workspaces/../admin/reconcile",
                f"{alias}/workspaces/%2e%2e/admin/backups",
            ]
        )

    before = disposable_nginx.upstream_requests()
    for target in targets:
        assert disposable_nginx.request(method, target, b"{}") == 404, target
    assert disposable_nginx.upstream_requests() == before


def test_ordinary_durable_health_and_static_routes_remain_available(
    disposable_nginx: DisposableNginx,
) -> None:
    before = disposable_nginx.upstream_requests()
    for alias in ALIASES:
        assert disposable_nginx.request("GET", f"{alias}/capabilities") == 418
        assert disposable_nginx.request("POST", f"{alias}/runs", b"{}") == 418
    for target in (
        "/health/live",
        "/stats/health/ready",
        "/stats/embed/health/live",
    ):
        assert disposable_nginx.request("GET", target) == 418
    assert disposable_nginx.upstream_requests() >= before + 9
    assert disposable_nginx.request("GET", "/stats/") == 200
    assert disposable_nginx.request("GET", "/stats/embed/") == 200


def test_ordinary_api_payloads_remain_bounded_to_one_mebibyte(
    disposable_nginx: DisposableNginx,
) -> None:
    before = disposable_nginx.upstream_requests()
    oversized = b"x" * (1024 * 1024 + 1)
    assert disposable_nginx.request("POST", "/api/v1/runs", oversized) == 413
    assert disposable_nginx.upstream_requests() == before


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
