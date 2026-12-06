from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import PurePosixPath
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
EXCLUDED_PARTS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "coverage",
    "dist",
    "node_modules",
}
EXCLUDED_FILES = {"uv.lock"}
REMOVED_DOMAIN = re.compile(
    r"as"
    r"say|q(?:[-_.+\'\"\s]*)p"
    r"cr|"
    r"(?<![A-Za-z0-9])(?:c"
    r"t|c"
    r"q)(?![A-Za-z0-9])|"
    r"hp"
    r"lc|chroma"
    r"togra|em"
    r"power|"
    r"quant"
    r"studio|step"
    r"one|"
    r"plate[-_ ]?"
    r"map|"
    r"(?<![A-Za-z0-9])instru"
    r"ment(?:s|ation)?(?![A-Za-z0-9])|"
    r"post"
    r"gres(?:ql)?|asy"
    r"ncpg|psy"
    r"copg|sql"
    r"alchemy|"
    r"bms_analy"
    r"tical_data|moc"
    r"ca2|qs"
    r"lib",
    re.IGNORECASE,
)
RUNTIME_SECURITY = re.compile(
    r"attach[-_ ]?(?:database|sqlite)|sqlite[-_ ]?attach|"
    r"arbitrary[-_ ]?(?:sql|code|shell)|subprocess|child[-_ ]?process|os\.system|"
    r"shell\s*=\s*true|(?:exec|eval)\s*\(|"
    r"proxy[-_ ]?pass(?!\s+http://127\.0\.0\.1:18181;)|allow[-_ ]?origins|"
    r"access[-_ ]?control[-_ ]?allow[-_ ]?origin|"
    r"(?<![A-Za-z0-9])(?:requests|axios)(?![A-Za-z0-9])\s*\.|"
    r"(?<![A-Za-z0-9])(?:httpx|aiohttp)(?![A-Za-z0-9])|urllib\.request|socket\s*\.|"
    r"fetch\s*\(\s*['\"]https?://|(?:curl|wget)\s+https?://|"
    r"(?:local|session)[-_ ]?storage|indexed[-_ ]?db|"
    r"(?<![A-Za-z0-9])iframe(?![A-Za-z0-9])|"
    r"(?<![A-Za-z0-9])embed(?![A-Za-z0-9])",
    re.IGNORECASE,
)
FOLDED_RUNTIME_SECURITY = re.compile(
    r"^(?:exec(?:ute)?|eval)$|attach[-_ ]?(?:database|sqlite)|"
    r"https?://|(?:local|session)[-_ ]?storage|indexed[-_ ]?db",
    re.IGNORECASE,
)


def _joined(*parts: str) -> str:
    return "".join(parts)


PROHIBITED_BOUNDARY_CASES = (
    _joined("C", "t"),
    _joined("C", "q"),
    _joined("plate", "Map"),
    _joined("quant", "studio"),
    _joined("step", "one"),
    _joined("instru", "ment"),
    "ATTACH DATABASE analytics",
    "sqlite_attach",
    "arbitrary_sql",
    "arbitraryCode",
    "shell=True",
    "proxy_pass http://example.invalid;",
    "proxyPass http://example.invalid;",
    "allow_origins=['*']",
    "Access-Control-Allow-Origin: *",
    "<iframe src='https://example.invalid'>",
    "embed",
    "requests.get('https://example.invalid')",
    "httpx.AsyncClient()",
    "aiohttp.ClientSession()",
    "urllib.request.urlopen('https://example.invalid')",
    "socket.create_connection(('example.invalid', 443))",
    "fetch('https://example.invalid')",
    "axios.get('https://example.invalid')",
    "curl https://example.invalid",
    "wget https://example.invalid",
    "localStorage.setItem('result', value)",
    "indexedDB.open('results')",
    "child_process.spawn('sh')",
    _joined("OWNER = '", "q", "' + '", "P", "CR'"),
    _joined("OWNER = '''", "q", "\n", "P", "CR'''"),
    _joined("OWNER = '", "q", ".", "P", "CR'"),
)
ALLOWED_LOCALHOST_NETWORK_LINE = (
    "compose.stats-toolkit.yml",
    'test: ["CMD", "python", "-c", "import urllib.request; '
    "urllib.request.urlopen('http://127.0.0.1:${BMS_STATS_API_PORT:-18181}/health/ready', "
    'timeout=5).read()"]',
)
ALLOWED_STANDARD_CACHE_LINE = (
    "docker/stats-toolkit-web.nginx.conf",
    _joined('add_header Cache-Control "no-', "sto", 're" always;'),
)
ALLOWED_TAILNET_MOUNT_LINES = {
    ("docker/stats-toolkit-web.nginx.conf", line)
    for line in (
        "location = /stats/embed {",
        "return 302 /stats/embed/;",
        "location = /stats/embed/health/live {",
        "location = /stats/embed/health/ready {",
        "location = /stats/embed/api/v1/admin {",
        "location ^~ /stats/embed/api/v1/admin/ {",
        "location = /stats/embed/api/v1/datasets/import {",
        "location = /stats/embed/api/v1/runs {",
        "location ^~ /stats/embed/api/v1/ {",
        "rewrite ^/stats/embed(/api/v1/.*)$ $1 break;",
        "location ^~ /stats/embed/assets/ {",
        "rewrite ^/stats/embed(/assets/.*)$ /stats$1 break;",
        "location /stats/embed/ {",
        "rewrite ^/stats/embed(/.*)$ /stats$1 break;",
    )
}
ALLOWED_ACTIVE_LINES = {
    ALLOWED_LOCALHOST_NETWORK_LINE,
    ALLOWED_STANDARD_CACHE_LINE,
    *ALLOWED_TAILNET_MOUNT_LINES,
}


def _is_utf8_text(path: Path) -> bool:
    try:
        path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return False
    return True


def _repository_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    if result.stdout and not result.stdout.endswith(b"\0"):
        raise RuntimeError("git ls-files returned an unterminated path record")

    files: list[Path] = []
    for raw_item in result.stdout.split(b"\0")[:-1]:
        if not raw_item:
            raise RuntimeError("git ls-files returned an empty path record")
        try:
            item = raw_item.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RuntimeError("git ls-files returned a non-UTF-8 path record") from exc
        canonical = PurePosixPath(item).as_posix()
        if item == "." or canonical != item:
            raise RuntimeError(
                f"git ls-files returned a noncanonical path record: {item!r}"
            )
        relative = Path(item)
        if relative.is_absolute() or any(part == ".." for part in relative.parts):
            raise RuntimeError(f"git ls-files returned an unsafe path: {item!r}")
        files.append(ROOT / relative)
    return files


def _active_files() -> list[Path]:
    return sorted(
        path
        for path in _repository_files()
        if path.is_file()
        and path.name not in EXCLUDED_FILES
        and not (set(path.relative_to(ROOT).parts) & EXCLUDED_PARTS)
        and _is_utf8_text(path)
    )


def _fold_constant_text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _fold_constant_text(node.left)
        right = _fold_constant_text(node.right)
        return None if left is None or right is None else left + right
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            folded = (
                _fold_constant_text(value.value)
                if isinstance(value, ast.FormattedValue)
                else _fold_constant_text(value)
            )
            if folded is None:
                return None
            parts.append(folded)
        return "".join(parts)
    return None


def _fragmented_runtime_hits(path: Path, text: str) -> list[str]:
    if path.suffix != ".py":
        return []
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError:
        return []
    hits: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.BinOp, ast.JoinedStr)):
            continue
        folded = _fold_constant_text(node)
        if folded is not None and FOLDED_RUNTIME_SECURITY.search(folded):
            hits.append(f"{path}:{node.lineno}: fragmented runtime authority")
    return hits


def test_active_platform_has_no_removed_domain_or_database_ownership() -> None:
    hits: list[str] = []
    for path in _active_files():
        relative = path.relative_to(ROOT)
        # Approved architecture records must be able to name retired systems and
        # forbidden capabilities while production surfaces remain free of them.
        if relative.parts[0] in {"docs", ".hermes"}:
            continue
        patterns = [REMOVED_DOMAIN]
        if "tests" not in relative.parts:
            patterns.append(RUNTIME_SECURITY)
        if any(pattern.search(relative.as_posix()) for pattern in patterns):
            hits.append(f"{relative}: forbidden path")
        text = path.read_text(encoding="utf-8")
        if RUNTIME_SECURITY in patterns:
            hits.extend(_fragmented_runtime_hits(relative, text))
        lines = text.splitlines()
        for pattern in patterns:
            for match in pattern.finditer(text):
                line_number = text.count("\n", 0, match.start()) + 1
                line = lines[line_number - 1] if lines else ""
                if (relative.as_posix(), line.strip()) not in ALLOWED_ACTIVE_LINES:
                    hits.append(f"{relative}:{line_number}: {line.strip()}")

    assert not hits, (
        "Removed ownership remains in active platform files:\n" + "\n".join(hits)
    )


def test_active_scan_includes_frozen_production_locks() -> None:
    files = _active_files()
    assert ROOT / "requirements-runtime.lock" in files
    assert ROOT / "requirements-dev.lock" in files


@pytest.mark.parametrize("payload", PROHIBITED_BOUNDARY_CASES)
def test_prohibited_boundary_patterns_reject_adversarial_variants(payload: str) -> None:
    assert REMOVED_DOMAIN.search(payload) or RUNTIME_SECURITY.search(payload), payload


def test_removed_domain_rejects_the_controlling_separation_stem() -> None:
    hostile = _joined("chroma", "togra")

    assert REMOVED_DOMAIN.search(hostile), hostile


@pytest.mark.parametrize(
    "relative",
    (
        "ui/tests/removed-surface.test.mjs",
        "scripts/launch-removed-service",
        "deploy/service.conf.in",
        "ui/vite.config.ts",
    ),
)
def test_repository_inventory_rejects_hostile_utf8_at_any_active_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: str
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    path = tmp_path / relative
    path.parent.mkdir(parents=True)
    path.write_text(_joined("q", "P", "CR", " runtime guide\n"), encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)

    assert path in _active_files()
    with pytest.raises(AssertionError):
        test_active_platform_has_no_removed_domain_or_database_ownership()


def test_fragmented_runtime_authority_patterns_are_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    hostile = tmp_path / "src" / "public.py"
    hostile.parent.mkdir(parents=True)
    hostile.write_text(
        """def public(payload, connection, window):
    statement = payload["sql"]
    execute = getattr(connection, "exec" + "ute")
    attached = "ATT" + "ACH DATA" + "BASE /tmp/hostile"
    network = "ht" + "tp://example.invalid"
    storage = getattr(window, "local" + "Storage")
    return execute(statement), attached, network, storage
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)

    with pytest.raises(AssertionError):
        test_active_platform_has_no_removed_domain_or_database_ownership()


def test_repository_inventory_includes_tracked_and_untracked_newline_filenames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tracked = tmp_path / "tracked\nnotice.txt"
    untracked = tmp_path / "untracked\nnotice.txt"
    tracked.write_text("tracked payload\n", encoding="utf-8")
    untracked.write_text("untracked payload\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "--", tracked.name], check=True)
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)

    files = _repository_files()

    assert tracked in files
    assert untracked in files


@pytest.mark.parametrize(
    "stdout",
    (
        b"\0",
        b".\0",
        b"valid.txt\0\0",
        b"nested//payload.txt\0",
        b"nested/./payload.txt\0",
    ),
)
def test_repository_inventory_rejects_malformed_nul_records(
    monkeypatch: pytest.MonkeyPatch, stdout: bytes
) -> None:
    completed = subprocess.CompletedProcess(
        args=("git", "ls-files"), returncode=0, stdout=stdout, stderr=b""
    )
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: completed)

    with pytest.raises(RuntimeError, match="path record"):
        _repository_files()


@pytest.mark.parametrize("tracked", (False, True))
def test_full_ownership_gate_rejects_hostile_newline_filename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tracked: bool
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    hostile_name = _joined("hostile\n", "q", "P", "CR", ".txt")
    path = tmp_path / hostile_name
    path.write_text("payload\n", encoding="utf-8")
    if tracked:
        subprocess.run(
            ["git", "-C", str(tmp_path), "add", "--", hostile_name], check=True
        )
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)

    with pytest.raises(AssertionError, match="forbidden path"):
        test_active_platform_has_no_removed_domain_or_database_ownership()


def test_documented_local_api_command_resolves_src_layout() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert ".venv/bin/uvicorn --app-dir src bms_stats_toolkit.app:app" in readme


def test_untracked_python_lock_is_not_required_by_active_workflows() -> None:
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    dockerfile = (ROOT / "docker/stats-toolkit-api.Dockerfile").read_text(
        encoding="utf-8"
    )
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert "uv.lock" in dockerignore
    assert "COPY pyproject.toml uv.lock" not in dockerfile
    assert "--locked" not in dockerfile
    assert "--locked" not in readme
    assert "--locked" not in ci


def test_python_build_and_ci_inputs_are_immutable_without_uv_lock() -> None:
    dockerfile = (ROOT / "docker/stats-toolkit-api.Dockerfile").read_text(
        encoding="utf-8"
    )
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    runtime_lock = ROOT / "requirements-runtime.lock"
    dev_lock = ROOT / "requirements-dev.lock"

    base_pattern = re.compile(
        r"^FROM python:3\.12-alpine3\.23@sha256:"
        r"601d3d3797e90e2534782e69c85fafb7971b43f24c7b1b079b7e48dd435e458d"
        r"(?: AS builder)?$",
        re.MULTILINE,
    )
    assert len(base_pattern.findall(dockerfile)) == 2
    assert runtime_lock.is_file()
    assert dev_lock.is_file()
    for lock in (runtime_lock, dev_lock):
        text = lock.read_text(encoding="utf-8")
        assert "==" in text
        assert "--hash=sha256:" in text
    assert "COPY requirements-runtime.lock /app/requirements-runtime.lock" in dockerfile
    assert "--require-hashes -r /app/requirements-runtime.lock" in dockerfile
    assert "requirements-dev.lock" in ci
    assert "--require-hashes -r requirements-dev.lock" in ci


def test_ci_generates_and_verifies_image_bound_spdx_inventory() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    checker = ROOT / "scripts/check_image_sbom.py"
    scanner = (
        "aquasec/trivy@sha256:"
        "cffe3f5161a47a6823fbd23d985795b3ed72a4c806da4c4df16266c02accdd6f"
    )

    assert checker.is_file()
    assert ci.count(scanner) == 2
    assert ci.count("image --format spdx-json") == 2
    assert ci.count("--mode write") == 2
    assert ci.count("--mode verify") == 2


def test_product_route_is_literal_stats_across_manifest_and_web_runtime() -> None:
    manifest = json.loads((ROOT / "addon-manifest.json").read_text(encoding="utf-8"))
    package = json.loads((ROOT / "ui/package.json").read_text(encoding="utf-8"))
    nginx = (ROOT / "docker/stats-toolkit-web.nginx.conf").read_text(encoding="utf-8")
    dockerfile = (ROOT / "docker/stats-toolkit-web.Dockerfile").read_text(
        encoding="utf-8"
    )
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert manifest["ui"] == {
        "mode": "remote-url",
        "route": "/stats",
        "entry_url": "http://127.0.0.1:18180/stats/",
    }
    assert package["scripts"]["build"].endswith("vite build --base /stats/")
    assert "listen 127.0.0.1:18180;" in nginx
    assert "listen 18180;" not in nginx
    assert "absolute_redirect off;" in nginx
    assert "return 302 /stats/;" not in nginx
    assert "try_files /stats/index.html =404;" in nginx
    assert nginx.count('if ($request_uri != "/") {') == 1
    assert (
        nginx.count('set $exact_root_request "$request_method / $server_protocol";')
        == 1
    )
    assert nginx.count("if ($request != $exact_root_request) {") == 1
    assert nginx.count("if ($request_method !~ ^(GET|HEAD)$) {") == 3
    assert nginx.count("return 405;") == 3
    assert "location = /stats {" in nginx
    assert "location = /stats/embed {" in nginx
    assert "return 302 /stats/embed/;" in nginx
    assert "location /stats/embed/ {" in nginx
    assert "location /stats/ {" in nginx
    assert "etag off;" in nginx
    assert "if_modified_since off;" in nginx
    assert ALLOWED_STANDARD_CACHE_LINE[1] in nginx
    assert nginx.count("try_files $uri $uri/ /stats/index.html;") == 2
    assert "/usr/share/nginx/html/stats" in dockerfile
    assert "http://127.0.0.1:18180/stats/" in readme


def test_required_product_name_is_consistent_across_published_surfaces() -> None:
    required = "BioModStack Stats Toolkit"
    manifest = json.loads((ROOT / "addon-manifest.json").read_text(encoding="utf-8"))
    package = json.loads((ROOT / "ui/package.json").read_text(encoding="utf-8"))

    assert (
        (ROOT / "README.md").read_text(encoding="utf-8").startswith(f"# {required}\n")
    )
    assert required in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert required in (ROOT / "src/bms_stats_toolkit/config.py").read_text(
        encoding="utf-8"
    )
    assert required in (ROOT / "ui/index.html").read_text(encoding="utf-8")
    index_html = (ROOT / "ui/index.html").read_text(encoding="utf-8")
    assert 'rel="icon"' in index_html
    assert "data:image/svg+xml" in index_html
    assert f"<h1>{required}</h1>" in (ROOT / "ui/src/main.tsx").read_text(
        encoding="utf-8"
    )
    assert manifest["display_name"] == required
    assert package["name"] == "bms-stats-toolkit-ui"


def test_retained_web_service_has_loopback_health_probe() -> None:
    compose = json.loads(
        subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                "compose.stats-toolkit.yml",
                "config",
                "--format",
                "json",
            ],
            cwd=ROOT,
            check=True,
            text=True,
            capture_output=True,
        ).stdout
    )
    health = compose["services"]["bms-stats-toolkit-web"]["healthcheck"]
    assert health["test"] == [
        "CMD",
        "wget",
        "-q",
        "--spider",
        "http://127.0.0.1:18180/stats/",
    ]


def test_container_final_layers_are_source_date_epoch_normalized() -> None:
    for relative in (
        "docker/stats-toolkit-api.Dockerfile",
        "docker/stats-toolkit-web.Dockerfile",
    ):
        dockerfile = (ROOT / relative).read_text(encoding="utf-8")
        assert "ARG SOURCE_DATE_EPOCH=0" in dockerfile
        assert 'touch -h -d "@${SOURCE_DATE_EPOCH}"' in dockerfile


def test_api_image_sanitizes_then_verifies_installed_distribution_text() -> None:
    dockerfile = (ROOT / "docker/stats-toolkit-api.Dockerfile").read_text(
        encoding="utf-8"
    )
    scanner = "scripts/sanitize_installed_distributions.py"
    installed_root = "/opt/venv/lib/python3.12/site-packages"

    assert (ROOT / scanner).is_file()
    copy_command = f"COPY --chmod=0555 {scanner} /app/{scanner}"
    install_command = "pip install --require-hashes"
    sanitize_command = f"/opt/venv/bin/python /app/{scanner} sanitize {installed_root}"
    verify_command = f"/opt/venv/bin/python /app/{scanner} verify {installed_root}"
    records_command = (
        f"/opt/venv/bin/python /app/{scanner} verify-records {installed_root}"
    )
    pip_check_command = "/opt/venv/bin/pip check"
    assert copy_command in dockerfile
    assert sanitize_command in dockerfile
    assert verify_command in dockerfile
    assert records_command in dockerfile
    assert dockerfile.count(pip_check_command) == 1
    assert dockerfile.index(install_command) < dockerfile.index(copy_command)
    assert dockerfile.index(copy_command) < dockerfile.index(sanitize_command)
    assert dockerfile.index(sanitize_command) < dockerfile.index(verify_command)
    assert dockerfile.index(verify_command) < dockerfile.index(records_command)
    assert dockerfile.index(records_command) < dockerfile.index(pip_check_command)
    assert "cp -a /app/scripts /normalized/rootfs/app/scripts" in dockerfile


def test_ci_actions_and_pip_audit_are_immutably_pinned() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    action_references = re.findall(r"^\s*- uses: ([^\s]+)$", ci, flags=re.MULTILINE)

    assert action_references
    assert all(re.fullmatch(r"[^@]+@[0-9a-f]{40}", ref) for ref in action_references)
    assert ".venv/bin/pip-audit" in ci
    assert '"pip-audit==2.9.0"' in pyproject


def test_readme_documents_agent_callable_versioned_surface() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert (
        "The durable API also owns workspaces, datasets, runs and artifacts" in readme
    )
    for path in (
        "/health/live",
        "/health/ready",
        "/api/v1/capabilities",
        "/api/v1/tools",
    ):
        assert f"| `GET` | `{path}` |" in readme
    assert "| `GET` | `/api/v1/tools/{tool_id}` |" in readme
    assert "| `POST` | `/api/v1/tools/{tool_id}/execute` |" in readme
    assert "curl -sS http://127.0.0.1:18181/api/v1/tools" in readme
    assert (
        "Public execution and registry dispatch remain later-phase work." not in readme
    )


def test_deployed_ui_uses_same_origin_for_exact_api_surface() -> None:
    main = (ROOT / "ui/src/main.tsx").read_text(encoding="utf-8")
    vite = (ROOT / "ui/vite.config.ts").read_text(encoding="utf-8")
    nginx = (ROOT / "docker/stats-toolkit-web.nginx.conf").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert "VITE_STATS_API_ORIGIN" not in main
    assert "VITE_STATS_API_ORIGIN" not in readme
    assert "window.location" not in main
    assert "fetch(`${apiOrigin}${path}`" not in main
    assert "fetch(path," in main
    assert "getJson<Health>('health/live')" in main
    assert "getJson<Health>('health/ready')" in main
    assert "getJson<CapabilityRegistry>('api/v1/capabilities')" in main
    assert "getJson<ToolCatalog>('api/v1/tools')" in main
    assert "'/health': 'http://127.0.0.1:18181'" in vite
    assert "'/api': 'http://127.0.0.1:18181'" in vite
    for path in ("/health/live", "/health/ready"):
        assert f"location = {path} {{" in nginx
    for path in ("/stats/health/live", "/stats/health/ready"):
        assert f"location = {path} {{" in nginx
    for path in ("/stats/embed/health/live", "/stats/embed/health/ready"):
        assert f"location = {path} {{" in nginx
    for path in ("/api/v1/", "/stats/api/v1/", "/stats/embed/api/v1/"):
        assert f"location ^~ {path} {{" in nginx
    assert "location /health/" not in nginx
    assert "location /api/" not in nginx
    assert "location /stats/api/" not in nginx
    assert "location /stats/embed/api/" not in nginx
    for path in (
        "/api/v1/datasets/import",
        "/stats/api/v1/datasets/import",
        "/stats/embed/api/v1/datasets/import",
    ):
        assert f"location = {path} {{" in nginx
    for path in ("/api/v1/runs", "/stats/api/v1/runs", "/stats/embed/api/v1/runs"):
        assert f"location = {path} {{" in nginx
    assert nginx.count("proxy_pass http://127.0.0.1:18181;") == 15


def _compose_service_block(compose: str, service: str) -> str:
    marker = f"  {service}:\n"
    assert marker in compose
    block = compose.split(marker, maxsplit=1)[1]
    next_service = re.search(r"\n  [A-Za-z0-9_.-]+:\n", block)
    return block if next_service is None else block[: next_service.start()]


def test_production_runtimes_are_least_privilege() -> None:
    api_dockerfile = (ROOT / "docker/stats-toolkit-api.Dockerfile").read_text(
        encoding="utf-8"
    )
    web_dockerfile = (ROOT / "docker/stats-toolkit-web.Dockerfile").read_text(
        encoding="utf-8"
    )
    compose = (ROOT / "compose.stats-toolkit.yml").read_text(encoding="utf-8")
    api_service = _compose_service_block(compose, "bms-stats-toolkit-api")
    web_service = _compose_service_block(compose, "bms-stats-toolkit-web")

    assert "USER 10001:10001" in api_dockerfile
    assert "chmod -R a=rX /app/src" in api_dockerfile
    assert (
        'CMD ["uvicorn", "bms_stats_toolkit.app:app", "--host", "127.0.0.1", "--port", "18181"]'
        in api_dockerfile
    )
    assert '"--host", "0.0.0.0"' not in api_dockerfile
    assert (
        "FROM mirror.gcr.io/library/node:24-bookworm-slim"
        "@sha256:6f7b03f7c2c8e2e784dcf9295400527b9b1270fd37b7e9a7285cf83b6951452d AS build"
        in web_dockerfile
    )
    assert (
        "FROM nginxinc/nginx-unprivileged:1.30.4-alpine3.24"
        "@sha256:dcea25a6593307a74b09e59a47f8695c4d56943750e45add532ae0bf8b24bfd6"
        in web_dockerfile
    )
    assert "USER 101:101" in web_dockerfile
    assert (
        "COPY --chown=101:101 --chmod=0444 docker/stats-toolkit-web.nginx.conf "
        "/etc/nginx/conf.d/default.conf" in web_dockerfile
    )
    assert (
        "COPY --from=build --chown=101:101 /app/ui/dist "
        "/usr/share/nginx/html/stats" in web_dockerfile
    )

    for service, user in ((api_service, "10001:10001"), (web_service, "101:101")):
        assert f'user: "{user}"' in service
        assert "read_only: true" in service
        assert "cap_drop:\n      - ALL" in service
        assert "security_opt:\n      - no-new-privileges:true" in service
        assert "/tmp:size=16m,mode=1777" in service
