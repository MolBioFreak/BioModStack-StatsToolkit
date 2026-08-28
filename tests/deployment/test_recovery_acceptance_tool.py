from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import json


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "accept-stats-toolkit-recovery.sh"
ACCEPTANCE_COMPOSE = ROOT / "compose.stats-toolkit.recovery-acceptance.yml"
SOURCE_REVISION = "0123456789abcdef0123456789abcdef01234567"
IMAGE_ID = "sha256:" + "89abcdef" * 8


def _fake_tool(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\nset -eu\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _harness(
    tmp_path: Path, *, fail_health: bool = False
) -> tuple[subprocess.CompletedProcess[str], str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "commands.log"
    _fake_tool(
        bin_dir / "docker",
        r"""
printf 'docker' >> "$BMS_FAKE_LOG"
printf ' <%s>' "$@" >> "$BMS_FAKE_LOG"
printf '\n' >> "$BMS_FAKE_LOG"
case " $* " in
  *" --force-recreate "*) touch "$BMS_FAKE_STATE" ;;
  *" ps -q bms-stats-toolkit-api "*)
    if [ -e "$BMS_FAKE_STATE" ]; then printf '%s\n' cid_after; else printf '%s\n' cid_before; fi
    ;;
  *" volume inspect "*_restore_state*) exit 1 ;;
  *" inspect --format "*)
    printf '%s\n' "$BMS_FAKE_MOUNTS"
    ;;
esac
""",
    )
    _fake_tool(
        bin_dir / "curl",
        r"""
printf 'curl' >> "$BMS_FAKE_LOG"
printf ' <%s>' "$@" >> "$BMS_FAKE_LOG"
printf '\n' >> "$BMS_FAKE_LOG"
url=""
for value in "$@"; do url="$value"; done
case "$url" in
  */health/ready)
    if [ "${BMS_FAKE_FAIL_HEALTH:-0}" = 1 ]; then exit 22; fi
    printf '%s\n' '{"status":"ready"}' ;;
  */api/v1/workspaces)
    printf '%s\n' '{"workspace_id":"ws_acceptance","name":"recovery-acceptance-marker"}' ;;
  */api/v1/workspaces/ws_acceptance)
    printf '%s\n' '{"workspace_id":"ws_acceptance","name":"recovery-acceptance-marker"}' ;;
  */api/v1/admin/backups)
    printf '%s\n' '{"backup_id":"bkp_0123456789abcdef0123456789abcdef"}' ;;
  *) printf '%s\n' '{}' ;;
esac
""",
    )
    _fake_tool(bin_dir / "sleep", ":")
    environment = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "BMS_FAKE_LOG": str(log),
        "BMS_FAKE_STATE": str(tmp_path / "replaced"),
        "BMS_FAKE_MOUNTS": json.dumps(
            [
                {
                    "Name": "bms-stats-accept-harness_bms_stats_toolkit_backups",
                    "Destination": "/backup",
                    "RW": False,
                },
                {
                    "Name": "bms-stats-accept-harness-restore_restore_state",
                    "Destination": "/restore",
                    "RW": True,
                },
            ]
        ),
        "BMS_FAKE_FAIL_HEALTH": "1" if fail_health else "0",
        "BMS_STATS_ACCEPT_RUN_ID": "harness",
    }
    result = subprocess.run(
        [
            str(SCRIPT),
            "--execute",
            "--image",
            IMAGE_ID,
            "--source-revision",
            SOURCE_REVISION,
            "--api-port",
            "49181",
            "--restore-port",
            "49182",
        ],
        cwd=ROOT,
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    return result, log.read_text(encoding="utf-8")


def test_recovery_acceptance_compose_has_isolated_read_only_backup_contract() -> None:
    environment = {
        **os.environ,
        "BMS_STATS_IMAGE_REFERENCE": IMAGE_ID,
        "BMS_STATS_SOURCE_REVISION": SOURCE_REVISION,
        "BMS_STATS_IMAGE_DIGEST": IMAGE_ID,
        "BMS_STATS_BACKUP_VOLUME": "accept_backups",
        "BMS_STATS_RESTORE_VOLUME": "accept_restore",
        "BMS_STATS_BACKUP_ID": "bkp_0123456789abcdef0123456789abcdef",
        "BMS_STATS_RESTORE_PORT": "49182",
    }
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(ACCEPTANCE_COMPOSE),
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    assert result.returncode == 0, result.stdout
    rendered = json.loads(result.stdout)
    services = rendered["services"]
    restore_mounts = services["recovery-restore"]["volumes"]
    api_mounts = services["recovery-api"]["volumes"]

    assert any(
        item["target"] == "/backup" and item["read_only"] for item in restore_mounts
    )
    assert any(
        item["target"] == "/restore" and not item.get("read_only", False)
        for item in restore_mounts
    )
    assert all(item["source"] != "stats_toolkit_state" for item in restore_mounts)
    assert all(item["source"] != "stats_toolkit_state" for item in api_mounts)
    assert services["recovery-api"]["ports"] == [
        {
            "mode": "ingress",
            "target": 18181,
            "published": "49182",
            "protocol": "tcp",
            "host_ip": "127.0.0.1",
        }
    ]
    assert services["recovery-restore"]["network_mode"] == "none"
    for service_name in ("restore-init", "recovery-restore", "recovery-api"):
        service = services[service_name]
        assert service["cap_drop"] == ["ALL"]
        assert service["security_opt"] == ["no-new-privileges:true"]
    assert services["restore-init"]["cap_add"] == ["CHOWN"]
    assert "cap_add" not in services["recovery-restore"]
    assert "cap_add" not in services["recovery-api"]


def test_recovery_acceptance_tool_executes_force_replace_restore_and_cleanup(
    tmp_path: Path,
) -> None:
    assert stat.S_IMODE(SCRIPT.stat().st_mode) & 0o111

    result, commands = _harness(tmp_path)

    assert result.returncode == 0, result.stdout
    assert "--force-recreate" in commands
    assert "recovery-restore" in commands
    assert "recovery-api" in commands
    assert commands.count(" <down>") == 2
    assert commands.count("--volumes") >= 2
    assert "acceptance passed" in result.stdout


def test_recovery_acceptance_tool_cleans_both_projects_on_failure(
    tmp_path: Path,
) -> None:
    result, commands = _harness(tmp_path, fail_health=True)

    assert result.returncode != 0
    assert commands.count(" <down>") == 2
    assert commands.count("--volumes") >= 2
