#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["pytest==9.1.1"]
# ///
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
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
NORMALIZED_ALTERNATE_ROOT_TARGETS = (
    "/foo/..",
    "/foo/../",
    "/.",
    "/./",
    "/%2e",
    "/%2e/",
    "/%2e%2f",
    "/%2e%2F",
    "//",
    "///",
    "/%2f",
    "/%2F",
    "/foo%2f..",
    "/foo%2F../",
    "/\\",
    "/%5c",
    "/foo\\..",
    "/foo/%5c..",
    "/?probe=true",
    "/?",
    "/#fragment",
    "/#",
    "http://localhost/",
)
REVIEWER_REPRO_ROOT_TARGETS = ("/foo/..", "/foo/../", "/%2e", "/%2e/", "//")
RAW_ROOT_GUARD = (
    '        if ($request_uri != "/") {\n'
    "            return 404;\n"
    "        }\n"
    '        set $exact_root_request "$request_method / $server_protocol";\n'
    "        if ($request != $exact_root_request) {\n"
    "            return 404;\n"
    "        }\n"
)


@dataclass(frozen=True)
class DisposableNginx:
    api_container: str
    web_container: str

    @dataclass(frozen=True)
    class Response:
        status: int
        headers: dict[str, str]
        body: bytes

    def response(self, method: str, target: str, body: bytes = b"") -> Response:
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
            head, separator, response_body = completed.stdout.partition(b"\r\n\r\n")
            status_line, *header_lines = head.split(b"\r\n")
            match = re.fullmatch(rb"HTTP/1\.[01] ([0-9]{3})(?: .*)?", status_line)
            if match is not None:
                headers = {
                    key.decode("ascii").lower(): value.decode("latin-1").strip()
                    for line in header_lines
                    for key, delimiter, value in (line.partition(b":"),)
                    if delimiter
                }
                return self.Response(
                    status=int(match.group(1)),
                    headers=headers,
                    body=response_body if separator else b"",
                )
            time.sleep(0.1)
        assert completed is not None
        raise AssertionError(
            f"no HTTP status for {method} {target}: "
            f"stdout={completed.stdout!r} stderr={completed.stderr!r}"
        )

    def request(self, method: str, target: str, body: bytes = b"") -> int:
        return self.response(method, target, body).status

    def request_declared_length(
        self, method: str, target: str, content_length: int
    ) -> int:
        raw = (
            f"{method} {target} HTTP/1.1\r\n"
            "Host: localhost\r\n"
            f"Content-Length: {content_length}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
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
            input=raw,
            check=False,
            capture_output=True,
        )
        status_line = completed.stdout.split(b"\r\n", 1)[0]
        match = re.fullmatch(rb"HTTP/1\.[01] ([0-9]{3})(?: .*)?", status_line)
        assert match is not None, (method, target, completed.stdout, completed.stderr)
        return int(match.group(1))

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


@contextmanager
def _running_disposable_nginx(
    *,
    web_config_text: str | None = None,
) -> Iterator[DisposableNginx]:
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
            "    client_max_body_size 512m;\n"
            "    access_log /tmp/api-access.log;\n"
            "    location / { return 418; }\n"
            "}\n",
            encoding="utf-8",
        )
        stub_config.chmod(0o644)
        web_config = root / "web.conf"
        web_config.write_text(
            web_config_text
            if web_config_text is not None
            else (ROOT / "docker/stats-toolkit-web.nginx.conf").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )
        web_config.chmod(0o644)
        static_root = root / "stats"
        static_root.mkdir(mode=0o755)
        (static_root / "index.html").write_text("STATIC_OK\n", encoding="utf-8")
        (static_root / "assets").mkdir()
        (static_root / "assets/index-a1b2c3d4.js").write_bytes(b"export {};")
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
                    f"{web_config}:/etc/nginx/conf.d/default.conf:ro",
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


@pytest.fixture(scope="module")
def disposable_nginx() -> Iterator[DisposableNginx]:
    with _running_disposable_nginx() as containers:
        yield containers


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


@pytest.mark.parametrize("path", ["/stats/assets", "/stats/embed/assets"])
def test_bundle_paths_never_return_the_spa(
    disposable_nginx: DisposableNginx, path: str
) -> None:
    assert disposable_nginx.request("GET", path + "/missing.js") == 404
    result = disposable_nginx.response("GET", path + "/index-a1b2c3d4.js")
    assert result.status == 200 and result.body == b"export {};"
    assert "javascript" in result.headers["content-type"]
    assert "immutable" in result.headers["cache-control"]


def test_bare_ingress_upstream_stays_inside_embed(
    disposable_nginx: DisposableNginx,
) -> None:
    response = disposable_nginx.response("GET", "/stats")
    assert response.status == 302
    assert response.headers["location"] == "/stats/embed/"
    assert disposable_nginx.request("GET", "/stats/embed/") == 200


def test_stripped_ingress_root_serves_only_the_toolkit_entry(
    disposable_nginx: DisposableNginx,
) -> None:
    get_response = disposable_nginx.response("GET", "/")
    assert get_response.status == 200
    assert get_response.body == b"STATIC_OK\n"
    assert "location" not in get_response.headers
    assert get_response.headers["cache-control"] == "no-store"
    assert "etag" not in get_response.headers

    head_response = disposable_nginx.response("HEAD", "/")
    assert head_response.status == 200
    assert head_response.body == b""
    assert "location" not in head_response.headers
    assert head_response.headers["cache-control"] == "no-store"
    assert "etag" not in head_response.headers

    before = disposable_nginx.upstream_requests()
    assert disposable_nginx.request("POST", "/", b"{}") == 405
    assert disposable_nginx.upstream_requests() == before

    for target in ("/index.html", "/assets/app.js", "/etc/passwd"):
        assert disposable_nginx.request("GET", target) == 404, target


@pytest.mark.parametrize("method", ["GET", "HEAD", "POST"])
def test_normalized_alternate_root_targets_fail_closed(
    disposable_nginx: DisposableNginx,
    method: str,
) -> None:
    for target in NORMALIZED_ALTERNATE_ROOT_TARGETS:
        response = disposable_nginx.response(method, target)
        assert response.status == 404, (method, target, response)
        assert response.body != b"STATIC_OK\n", (method, target)


def test_raw_root_guard_negative_control_reproduces_review_finding() -> None:
    config = (ROOT / "docker/stats-toolkit-web.nginx.conf").read_text(encoding="utf-8")
    assert config.count(RAW_ROOT_GUARD) == 1
    unguarded_config = config.replace(RAW_ROOT_GUARD, "", 1)

    with _running_disposable_nginx(web_config_text=unguarded_config) as nginx:
        for target in REVIEWER_REPRO_ROOT_TARGETS:
            response = nginx.response("GET", target)
            assert response.status == 200, (target, response)
            assert response.body == b"STATIC_OK\n", target


def test_origin_only_ingress_stripping_cannot_escape_the_external_mount(
    disposable_nginx: DisposableNginx,
) -> None:
    external_mount = "/stats/embed"
    external_entry = f"{external_mount}/"
    stripped_entry = external_entry.removeprefix(external_mount)
    assert stripped_entry == "/"

    entry_response = disposable_nginx.response("GET", stripped_entry)
    assert entry_response.status == 200
    assert entry_response.body == b"STATIC_OK\n"
    assert "location" not in entry_response.headers

    external_api = f"{external_mount}/api/v1/capabilities"
    stripped_api = external_api.removeprefix(external_mount)
    assert stripped_api == "/api/v1/capabilities"
    assert disposable_nginx.request("GET", stripped_api) == 418


def test_ordinary_api_payloads_remain_bounded_to_one_mebibyte(
    disposable_nginx: DisposableNginx,
) -> None:
    before = disposable_nginx.upstream_requests()
    oversized = b"x" * (1024 * 1024 + 1)
    for alias in ALIASES:
        assert (
            disposable_nginx.request("POST", f"{alias}/workspaces", oversized) == 413
        ), alias
    assert disposable_nginx.upstream_requests() == before


def test_runs_and_dataset_import_routes_honor_tiered_body_size_limits(
    disposable_nginx: DisposableNginx,
) -> None:
    two_mib = b"x" * (2 * 1024 * 1024)
    for alias in ALIASES:
        assert disposable_nginx.request("POST", f"{alias}/runs", two_mib) == 418, alias
        assert (
            disposable_nginx.request("POST", f"{alias}/datasets/import", two_mib) == 418
        ), alias
    before = disposable_nginx.upstream_requests()
    for alias in ALIASES:
        assert (
            disposable_nginx.request_declared_length(
                "POST", f"{alias}/runs", 16 * 1024 * 1024 + 1
            )
            == 413
        ), alias
        assert (
            disposable_nginx.request_declared_length(
                "POST", f"{alias}/datasets/import", 512 * 1024 * 1024 + 1
            )
            == 413
        ), alias
    assert disposable_nginx.upstream_requests() == before


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
