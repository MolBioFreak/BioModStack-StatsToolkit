from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
from types import ModuleType

import pytest


ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = ROOT / "compose.stats-toolkit.yml"
INIT_SCRIPT = ROOT / "docker" / "initialize_stats_toolkit_volumes.py"
ACTIVE_VOLUME = "bms_stats_toolkit_state"
BACKUP_VOLUME = "bms_stats_toolkit_backups"
ACTIVE_ROOT = "/var/lib/bms-stats-toolkit"
BACKUP_ROOT = "/var/backups/bms-stats-toolkit"
EXPECTED_ENVIRONMENT = {
    "BMS_STATS_STATE_ROOT": ACTIVE_ROOT,
    "BMS_STATS_SQLITE_PATH": f"{ACTIVE_ROOT}/stats-metadata.sqlite3",
    "BMS_STATS_DUCKDB_PATH": f"{ACTIVE_ROOT}/stats-analytics.duckdb",
    "BMS_STATS_ARTIFACT_ROOT": f"{ACTIVE_ROOT}/artifacts",
    "BMS_STATS_BACKUP_ROOT": BACKUP_ROOT,
    "BMS_STATS_ALLOWED_PARQUET_ROOTS": "",
    "TMPDIR": f"{ACTIVE_ROOT}/.tmp",
    "BMS_STATS_SOURCE_REVISION": "0123456789abcdef0123456789abcdef01234567",
    "BMS_STATS_IMAGE_DIGEST": "sha256:" + "89abcdef" * 8,
}
SOURCE_REVISION = EXPECTED_ENVIRONMENT["BMS_STATS_SOURCE_REVISION"]
IMAGE_DIGEST = EXPECTED_ENVIRONMENT["BMS_STATS_IMAGE_DIGEST"]


def _render_compose(
    *,
    api_port: str | None = None,
    allowed_parquet_roots: str | None = None,
) -> dict[str, object]:
    environment = os.environ.copy()
    environment["BMS_STATS_SOURCE_REVISION"] = SOURCE_REVISION
    environment["BMS_STATS_IMAGE_DIGEST"] = IMAGE_DIGEST
    if api_port is None:
        environment.pop("BMS_STATS_API_PORT", None)
    else:
        environment["BMS_STATS_API_PORT"] = api_port
    if allowed_parquet_roots is None:
        environment.pop("BMS_STATS_ALLOWED_PARQUET_ROOTS", None)
    else:
        environment["BMS_STATS_ALLOWED_PARQUET_ROOTS"] = allowed_parquet_roots
    completed = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(COMPOSE_FILE),
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=environment,
        check=True,
        text=True,
        capture_output=True,
    )
    return json.loads(completed.stdout)


def _compose_config_without_identity(*missing: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["BMS_STATS_SOURCE_REVISION"] = SOURCE_REVISION
    environment["BMS_STATS_IMAGE_DIGEST"] = IMAGE_DIGEST
    for name in missing:
        environment.pop(name, None)
    return subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE_FILE), "config", "--quiet"],
        cwd=ROOT,
        env=environment,
        check=False,
        text=True,
        capture_output=True,
    )


def _volume_map(service: dict[str, object]) -> dict[str, dict[str, object]]:
    volumes = service.get("volumes", [])
    assert isinstance(volumes, list)
    return {str(volume["target"]): volume for volume in volumes}


def _load_init_module() -> ModuleType:
    assert INIT_SCRIPT.is_file(), (
        "the fixed-path volume initializer must be image-built"
    )
    spec = importlib.util.spec_from_file_location(
        "stats_toolkit_volume_init", INIT_SCRIPT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_rendered_compose_declares_exactly_two_distinct_named_volumes() -> None:
    compose = _render_compose()
    volumes = compose.get("volumes")

    assert isinstance(volumes, dict)
    assert set(volumes) == {ACTIVE_VOLUME, BACKUP_VOLUME}
    assert volumes[ACTIVE_VOLUME]["name"] != volumes[BACKUP_VOLUME]["name"]

    services = compose["services"]
    api_mounts = _volume_map(services["bms-stats-toolkit-api"])
    assert set(api_mounts) == {ACTIVE_ROOT, BACKUP_ROOT}
    assert api_mounts[ACTIVE_ROOT]["type"] == "volume"
    assert api_mounts[ACTIVE_ROOT]["source"] == ACTIVE_VOLUME
    assert api_mounts[BACKUP_ROOT]["type"] == "volume"
    assert api_mounts[BACKUP_ROOT]["source"] == BACKUP_VOLUME
    assert api_mounts[ACTIVE_ROOT]["source"] != api_mounts[BACKUP_ROOT]["source"]
    assert not api_mounts[ACTIVE_ROOT].get("read_only", False)
    assert not api_mounts[BACKUP_ROOT].get("read_only", False)

    active = PurePosixPath(ACTIVE_ROOT)
    backup = PurePosixPath(BACKUP_ROOT)
    assert active not in backup.parents
    assert backup not in active.parents


def test_api_is_permanently_non_root_read_only_and_explicitly_configured() -> None:
    api = _render_compose()["services"]["bms-stats-toolkit-api"]

    assert api["user"] == "10001:10001"
    assert api["read_only"] is True
    assert api["cap_drop"] == ["ALL"]
    assert api["security_opt"] == ["no-new-privileges:true"]
    assert api["environment"] == EXPECTED_ENVIRONMENT
    assert api["tmpfs"] == ["/tmp:size=16m,mode=1777"]
    assert api["network_mode"] == "host"
    assert "ports" not in api
    assert "expose" not in api
    assert api["command"] == [
        "uvicorn",
        "bms_stats_toolkit.app:app",
        "--host",
        "127.0.0.1",
        "--port",
        "18181",
    ]


@pytest.mark.parametrize(
    "missing", ["BMS_STATS_SOURCE_REVISION", "BMS_STATS_IMAGE_DIGEST"]
)
def test_compose_refuses_to_render_without_required_deployment_identity(
    missing: str,
) -> None:
    completed = _compose_config_without_identity(missing)

    assert completed.returncode != 0
    assert missing in completed.stderr


def test_api_waits_for_bounded_root_init_to_complete_successfully() -> None:
    services = _render_compose()["services"]
    init = services["bms-stats-toolkit-volume-init"]
    api = services["bms-stats-toolkit-api"]

    assert init["user"] == "0:0"
    assert init["read_only"] is True
    assert init["restart"] == "no"
    assert init["network_mode"] == "none"
    assert init["cap_drop"] == ["ALL"]
    assert set(init["cap_add"]) == {"CHOWN", "DAC_OVERRIDE", "FOWNER"}
    assert init["security_opt"] == ["no-new-privileges:true"]
    assert init["command"] == [
        "python",
        "/app/docker/initialize_stats_toolkit_volumes.py",
    ]
    init_mounts = _volume_map(init)
    assert set(init_mounts) == {ACTIVE_ROOT, BACKUP_ROOT}
    assert init_mounts[ACTIVE_ROOT]["type"] == "volume"
    assert init_mounts[ACTIVE_ROOT]["source"] == ACTIVE_VOLUME
    assert init_mounts[BACKUP_ROOT]["type"] == "volume"
    assert init_mounts[BACKUP_ROOT]["source"] == BACKUP_VOLUME
    assert "environment" not in init
    assert "tmpfs" not in init
    assert api["depends_on"]["bms-stats-toolkit-volume-init"] == {
        "condition": "service_completed_successfully",
        "required": True,
    }


def test_default_and_isolated_api_commands_are_loopback_only() -> None:
    default = _render_compose()["services"]["bms-stats-toolkit-api"]
    isolated = _render_compose(api_port="19181")["services"]["bms-stats-toolkit-api"]

    assert default["command"][-3:] == ["127.0.0.1", "--port", "18181"]
    assert isolated["command"][-3:] == ["127.0.0.1", "--port", "19181"]
    assert "127.0.0.1:18181/health/ready" in default["healthcheck"]["test"][-1]
    assert "127.0.0.1:19181/health/ready" in isolated["healthcheck"]["test"][-1]
    rendered = json.dumps(_render_compose(), sort_keys=True)
    assert "0.0.0.0" not in rendered
    assert "18182" not in rendered

    nginx = (ROOT / "docker/stats-toolkit-web.nginx.conf").read_text(encoding="utf-8")
    assert "listen 127.0.0.1:18180;" in nginx
    assert "listen 18180;" not in nginx
    assert "location /stats/ {" in nginx


def test_nginx_routes_complete_durable_api_namespace_under_all_mounts() -> None:
    nginx = (ROOT / "docker/stats-toolkit-web.nginx.conf").read_text(encoding="utf-8")

    expected_prefixes = (
        "location ^~ /api/v1/ {",
        "location ^~ /stats/api/v1/ {",
        "location ^~ /stats/embed/api/v1/ {",
    )
    denied_admin_namespaces = (
        "/api/v1/admin",
        "/stats/api/v1/admin",
        "/stats/embed/api/v1/admin",
    )
    for location in expected_prefixes:
        assert nginx.count(location) == 1
    for namespace in denied_admin_namespaces:
        exact = f"location = {namespace} {{"
        prefix = f"location ^~ {namespace}/ {{"
        broad = f"location ^~ {namespace.removesuffix('/admin')}/ {{"
        assert nginx.count(exact) == 1
        assert nginx.count(prefix) == 1
        assert nginx.index(exact) < nginx.index(broad)
        assert nginx.index(prefix) < nginx.index(broad)

    assert nginx.count("return 404;") == 8
    assert nginx.count('if ($request_uri != "/") {') == 1
    assert nginx.count("if ($request != $exact_root_request) {") == 1
    assert "listen 127.0.0.1:18180;" in nginx
    assert "client_max_body_size 1m;" in nginx
    assert "limit_except" not in nginx
    assert "rewrite ^/stats(/api/v1/.*)$ $1 break;" in nginx
    assert "rewrite ^/stats/embed(/api/v1/.*)$ $1 break;" in nginx
    assert "location /api/" not in nginx
    assert "location /stats/api/" not in nginx
    assert "location /stats/embed/api/" not in nginx
    assert "proxy_pass http://127.0.0.1:18181;" in nginx
    assert "proxy_pass http://$" not in nginx


def test_nginx_tailnet_embed_mount_has_health_and_immutable_static_aliases() -> None:
    nginx = (ROOT / "docker/stats-toolkit-web.nginx.conf").read_text(encoding="utf-8")

    for health_path in ("live", "ready"):
        assert f"location = /stats/embed/health/{health_path} {{" in nginx
        assert f"rewrite ^ /health/{health_path} break;" in nginx
    assert "location = /stats/embed {" in nginx
    assert "return 302 /stats/embed/;" in nginx
    assert "location /stats/embed/ {" in nginx
    assert "rewrite ^/stats/embed(/.*)$ /stats$1 break;" in nginx
    assert "location = / {" in nginx
    assert "try_files /stats/index.html =404;" in nginx
    assert nginx.count('add_header Cache-Control "no-store" always;') == 3
    assert nginx.count("try_files $uri $uri/ /stats/index.html;") == 2


def test_operator_runbook_uses_origin_only_tailnet_mapping() -> None:
    runbook = (ROOT / "docs/operators/stats-toolkit-durable-compose.md").read_text(
        encoding="utf-8"
    )

    assert "tailscale serve --set-path /stats/embed http://127.0.0.1:18180" in runbook
    assert "/stats/embed -> http://127.0.0.1:18180" in runbook
    assert "strips the configured `/stats/embed` prefix" in runbook
    assert "reaches the web origin as exact `/`" in runbook
    assert "no redirect or `Location` header" in runbook
    assert "no other root-relative static path is exposed" in runbook
    assert "dynamic collection and resource-ID suffixes" in runbook
    assert "fixed backend-path mappings" in runbook
    assert "returns `404` at Nginx" in runbook
    assert "private-client boundary" in runbook
    assert "matches the normalized URI" in runbook
    assert "tests/deployment/test_nginx_private_admin_smoke.py" in runbook
    assert "disposable, isolated Nginx containers" in runbook
    assert "http://127.0.0.1:18180/api/v1" not in runbook


def test_api_image_has_only_api_expose_and_fixed_initializer() -> None:
    dockerfile = (ROOT / "docker/stats-toolkit-api.Dockerfile").read_text(
        encoding="utf-8"
    )
    expose_lines = [
        line.strip() for line in dockerfile.splitlines() if line.startswith("EXPOSE ")
    ]

    assert expose_lines == ["EXPOSE 18181"]
    assert "USER 10001:10001" in dockerfile
    assert "ARG BMS_STATS_SOURCE_REVISION" in dockerfile
    assert (
        'org.opencontainers.image.revision="${BMS_STATS_SOURCE_REVISION}"' in dockerfile
    )
    assert (
        'BMS_STATS_BUILT_SOURCE_REVISION="${BMS_STATS_SOURCE_REVISION}"' in dockerfile
    )
    assert (
        "COPY --chmod=0555 docker/initialize_stats_toolkit_volumes.py /app/docker/initialize_stats_toolkit_volumes.py"
        in dockerfile
    )

    rendered = _render_compose()
    services = rendered["services"]
    assert isinstance(services, dict)
    api = services["bms-stats-toolkit-api"]
    assert isinstance(api, dict)
    api_build = api["build"]
    assert isinstance(api_build, dict)
    assert api_build["args"] == {"BMS_STATS_SOURCE_REVISION": SOURCE_REVISION}


def test_initializer_sets_restrictive_mode_and_requested_owner_in_temp_roots(
    tmp_path: Path,
) -> None:
    module = _load_init_module()
    active = tmp_path / "active"
    backup = tmp_path / "backup"
    active.mkdir(mode=0o755)
    backup.mkdir(mode=0o755)

    module.initialize_roots(
        (active, backup),
        uid=os.getuid(),
        gid=os.getgid(),
        require_mounts=False,
    )

    for root in (active, backup, active / ".tmp"):
        assert root.is_dir()
        metadata = root.stat()
        assert stat.S_IMODE(metadata.st_mode) == 0o700
        assert metadata.st_uid == os.getuid()
        assert metadata.st_gid == os.getgid()


def test_initializer_rejects_symlinks_and_unexpected_objects_without_following(
    tmp_path: Path,
) -> None:
    module = _load_init_module()
    target = tmp_path / "target"
    target.mkdir(mode=0o755)
    symlink = tmp_path / "active"
    symlink.symlink_to(target, target_is_directory=True)
    backup = tmp_path / "backup"
    backup.mkdir()

    with pytest.raises(RuntimeError, match="symlink"):
        module.initialize_roots(
            (symlink, backup),
            uid=os.getuid(),
            gid=os.getgid(),
            require_mounts=False,
        )
    assert stat.S_IMODE(target.stat().st_mode) == 0o755

    regular_file = tmp_path / "not-a-directory"
    regular_file.write_text("do not mutate\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="directory"):
        module.initialize_roots(
            (regular_file, backup),
            uid=os.getuid(),
            gid=os.getgid(),
            require_mounts=False,
        )
    assert regular_file.read_text(encoding="utf-8") == "do not mutate\n"


def test_initializer_production_entrypoint_accepts_only_fixed_mounted_roots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_init_module()
    assert module.ROOTS == (Path(ACTIVE_ROOT), Path(BACKUP_ROOT))

    monkeypatch.setattr(module, "_read_mount_points", lambda: {})
    with pytest.raises(RuntimeError, match="dedicated mount point"):
        module.initialize_roots()


def test_operator_runbook_covers_durable_first_boot_and_isolated_recovery() -> None:
    runbook_path = ROOT / "docs" / "operators" / "stats-toolkit-durable-compose.md"
    assert runbook_path.is_file()
    runbook = runbook_path.read_text(encoding="utf-8")

    for required in (
        "scripts/deploy-stats-toolkit.sh --execute",
        "BMS_STATS_IMAGE_DIGEST",
        "docker image inspect --format '{{.Id}}' bms-stats-toolkit-api:local",
        "org.opencontainers.image.revision",
        "running container's `.Image`",
        "/api/v1/capabilities",
        "scripts/accept-stats-toolkit-recovery.sh --execute",
        "10001:10001",
        "mode=700",
        ACTIVE_VOLUME,
        BACKUP_VOLUME,
        ACTIVE_ROOT,
        BACKUP_ROOT,
        "docker compose -f compose.stats-toolkit.yml restart bms-stats-toolkit-api",
        "docker compose -f compose.stats-toolkit.yml up -d --force-recreate bms-stats-toolkit-api",
        "http://127.0.0.1:18180/stats/",
        "http://127.0.0.1:18181",
        "https://stats.example.ts.net/stats",
    ):
        assert required in runbook
    assert "18182 remains closed" in runbook
    assert "never mount the active state volume into a restore container" in runbook
    assert "never overwrite the active root" in runbook
    assert "does not authorize a production or `main` deployment" in runbook
    assert "refuses a dirty tree" in runbook
    assert "up -d --no-build" in runbook
    assert "not-a-commit" in runbook
    assert "latest" in runbook
    assert "up -d --build" not in runbook


def test_compose_forwards_parquet_roots_and_api_spool_tmpdir() -> None:
    default_env = _render_compose()["services"]["bms-stats-toolkit-api"]["environment"]
    assert default_env["TMPDIR"] == f"{ACTIVE_ROOT}/.tmp"
    assert default_env["BMS_STATS_ALLOWED_PARQUET_ROOTS"] == ""

    configured_env = _render_compose(
        allowed_parquet_roots="/srv/parquet/a:/srv/parquet/b"
    )["services"]["bms-stats-toolkit-api"]["environment"]
    assert configured_env["TMPDIR"] == f"{ACTIVE_ROOT}/.tmp"
    assert (
        configured_env["BMS_STATS_ALLOWED_PARQUET_ROOTS"]
        == "/srv/parquet/a:/srv/parquet/b"
    )


def test_initializer_rejects_symlink_and_file_tmp_spool_subdir(tmp_path: Path) -> None:
    module = _load_init_module()
    target = tmp_path / "external-tmp"
    target.mkdir(mode=0o755)
    active = tmp_path / "active"
    backup = tmp_path / "backup"
    active.mkdir(mode=0o755)
    backup.mkdir(mode=0o755)
    (active / ".tmp").symlink_to(target, target_is_directory=True)

    with pytest.raises(RuntimeError, match="symlink"):
        module.initialize_roots(
            (active, backup),
            uid=os.getuid(),
            gid=os.getgid(),
            require_mounts=False,
        )
    assert stat.S_IMODE(target.stat().st_mode) == 0o755

    (active / ".tmp").unlink()
    (active / ".tmp").write_text("not a dir\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="directory"):
        module.initialize_roots(
            (active, backup),
            uid=os.getuid(),
            gid=os.getgid(),
            require_mounts=False,
        )


def test_nginx_exact_import_and_runs_limits_preserve_default_one_mebibyte_cap() -> None:
    nginx = (ROOT / "docker/stats-toolkit-web.nginx.conf").read_text(encoding="utf-8")
    assert "client_max_body_size 1m;" in nginx

    def block(location_header: str) -> str:
        assert nginx.count(location_header) == 1, location_header
        after = nginx.split(location_header, maxsplit=1)[1]
        return after.split("\n    }", maxsplit=1)[0]

    for prefix in ("", "/stats", "/stats/embed"):
        import_block = block(f"location = {prefix}/api/v1/datasets/import {{")
        assert "client_max_body_size 512m;" in import_block
        assert "proxy_request_buffering off;" in import_block
        assert "proxy_read_timeout 300s;" in import_block
        assert "proxy_pass http://127.0.0.1:18181;" in import_block

        runs_block = block(f"location = {prefix}/api/v1/runs {{")
        assert "client_max_body_size 16m;" in runs_block
        assert "proxy_pass http://127.0.0.1:18181;" in runs_block
