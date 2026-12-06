from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "deploy-stats-toolkit.sh"
SOURCE_REVISION = "0123456789abcdef0123456789abcdef01234567"
IMAGE_ID = "sha256:" + "89abcdef" * 8
OTHER_IMAGE_ID = "sha256:" + "fedcba98" * 8


def _fake_python_tool(path: Path, body: str) -> None:
    path.write_text(f"#!{sys.executable}\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _harness(
    tmp_path: Path,
    *,
    running_image: str = IMAGE_ID,
    api_source: str = SOURCE_REVISION,
    api_image: str = IMAGE_ID,
    git_status_exit: int = 0,
) -> tuple[subprocess.CompletedProcess[str], list[dict[str, object]]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "commands.jsonl"
    _fake_python_tool(
        bin_dir / "git",
        f"""import sys
args = sys.argv[1:]
if "status" in args:
    if {git_status_exit!r}:
        raise SystemExit({git_status_exit!r})
    print("", end="")
elif "rev-parse" in args:
    print({SOURCE_REVISION!r})
else:
    raise SystemExit(2)
""",
    )
    _fake_python_tool(
        bin_dir / "docker",
        """import json
import os
import sys
args = sys.argv[1:]
with open(os.environ["BMS_FAKE_LOG"], "a", encoding="utf-8") as handle:
    handle.write(json.dumps({
        "args": args,
        "source_revision": os.environ.get("BMS_STATS_SOURCE_REVISION"),
        "image_reference": os.environ.get("BMS_STATS_IMAGE_REFERENCE"),
        "image_digest": os.environ.get("BMS_STATS_IMAGE_DIGEST"),
    }, sort_keys=True) + "\\n")
if args[:2] == ["image", "inspect"]:
    if "org.opencontainers.image.revision" in " ".join(args):
        print(os.environ["BMS_FAKE_SOURCE_REVISION"])
    else:
        print(os.environ["BMS_FAKE_IMAGE_ID"])
elif args and args[0] == "inspect":
    print(os.environ["BMS_FAKE_RUNNING_IMAGE"])
elif "ps" in args and "-q" in args:
    print("container-id")
""",
    )
    _fake_python_tool(
        bin_dir / "curl",
        """import json
import os
import sys
url = sys.argv[-1]
if url.endswith("/health/ready"):
    print(json.dumps({"status": "ready"}))
elif url.endswith("/api/v1/capabilities"):
    print(json.dumps({"deployment": {
        "source_revision": os.environ["BMS_FAKE_API_SOURCE"],
        "image_digest": os.environ["BMS_FAKE_API_IMAGE"],
    }}))
else:
    raise SystemExit(22)
""",
    )
    _fake_python_tool(bin_dir / "sleep", "")
    environment = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "BMS_FAKE_LOG": str(log),
        "BMS_FAKE_SOURCE_REVISION": SOURCE_REVISION,
        "BMS_FAKE_IMAGE_ID": IMAGE_ID,
        "BMS_FAKE_RUNNING_IMAGE": running_image,
        "BMS_FAKE_API_SOURCE": api_source,
        "BMS_FAKE_API_IMAGE": api_image,
    }
    result = subprocess.run(
        [
            str(SCRIPT),
            "--execute",
            "--project",
            "bms-stats-deploy-harness",
            "--api-port",
            "49183",
            "--api-only",
        ],
        cwd=ROOT,
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    events = (
        [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        if log.exists()
        else []
    )
    return result, events


def _args(event: dict[str, object]) -> list[str]:
    value = event["args"]
    assert isinstance(value, list)
    assert all(isinstance(item, str) for item in value)
    return value


def test_deployment_tool_builds_then_binds_exact_image_and_live_api(
    tmp_path: Path,
) -> None:
    assert SCRIPT.is_file()
    assert stat.S_IMODE(SCRIPT.stat().st_mode) & 0o111

    result, events = _harness(tmp_path)

    assert result.returncode == 0, result.stdout
    commands = [_args(event) for event in events]
    build_index = next(index for index, args in enumerate(commands) if "build" in args)
    inspect_index = next(
        index
        for index, args in enumerate(commands)
        if args[:2] == ["image", "inspect"]
        and "org.opencontainers.image.revision" not in " ".join(args)
    )
    up_index = next(index for index, args in enumerate(commands) if "up" in args)
    assert build_index < inspect_index < up_index
    assert "--build-arg" in commands[build_index]
    assert "BMS_STATS_SOURCE_REVISION" in commands[build_index]
    build = events[build_index]
    assert build["source_revision"] == SOURCE_REVISION
    assert build["image_reference"] == "bms-stats-toolkit-api:local"
    started = events[up_index]
    assert started["image_reference"] == IMAGE_ID
    assert started["image_digest"] == IMAGE_ID
    assert "deployment passed" in result.stdout


@pytest.mark.parametrize(
    ("running_image", "api_source", "api_image", "message"),
    [
        (
            OTHER_IMAGE_ID,
            SOURCE_REVISION,
            IMAGE_ID,
            "running container image identity mismatch",
        ),
        (IMAGE_ID, "f" * 40, IMAGE_ID, "API deployment identity mismatch"),
        (IMAGE_ID, SOURCE_REVISION, OTHER_IMAGE_ID, "API deployment identity mismatch"),
    ],
)
def test_deployment_tool_rejects_container_or_api_identity_spoof(
    tmp_path: Path,
    running_image: str,
    api_source: str,
    api_image: str,
    message: str,
) -> None:
    result, _ = _harness(
        tmp_path,
        running_image=running_image,
        api_source=api_source,
        api_image=api_image,
    )

    assert result.returncode != 0
    assert message in result.stdout


def test_deployment_tool_fails_closed_when_cleanliness_cannot_be_established(
    tmp_path: Path,
) -> None:
    result, events = _harness(tmp_path, git_status_exit=3)

    assert result.returncode != 0
    assert "unable to establish deployment candidate cleanliness" in result.stdout
    assert events == []
