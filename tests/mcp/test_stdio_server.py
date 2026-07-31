from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib
from typing import Any, Generator

import pytest

from bms_stats_toolkit.execution import TOOL_HANDLERS


EXPECTED_MCP_TOOLS = (
    "stats_get_capabilities",
    "stats_create_workspace",
    "stats_list_workspaces",
    "stats_get_workspace",
    "stats_import_dataset",
    "stats_list_datasets",
    "stats_get_dataset",
    "stats_get_dataset_schema",
    "stats_profile_dataset",
    "stats_preview_dataset",
    "stats_transform_dataset",
    "stats_list_tools",
    "stats_describe_tool",
    "stats_validate_run",
    "stats_run_tool",
    "stats_get_run",
    "stats_list_runs",
    "stats_rerun",
    "stats_list_run_artifacts",
    "stats_export_artifact",
)


class McpProcess:
    def __init__(self, tmp_path: Path) -> None:
        self.state = tmp_path / "state"
        self.backups = tmp_path / "backups"
        environment = {
            **os.environ,
            "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "BMS_STATS_STATE_ROOT": str(self.state),
            "BMS_STATS_BACKUP_ROOT": str(self.backups),
            "BMS_STATS_MAX_UPLOAD_BYTES": "256",
            "BMS_STATS_MAX_EXECUTION_BODY_BYTES": "65536",
        }
        self.process = subprocess.Popen(
            [sys.executable, "-m", "bms_stats_toolkit.mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
        )
        assert self.process.stdin is not None
        assert self.process.stdout is not None
        self._next_id = 1

    def request(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        request_id = self._next_id
        self._next_id += 1
        frame: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            frame["params"] = params
        self.raw(json.dumps(frame, separators=(",", ":")).encode() + b"\n")
        response = self.read()
        assert response.get("id") == request_id
        return response

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        frame: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            frame["params"] = params
        self.raw(json.dumps(frame, separators=(",", ":")).encode() + b"\n")

    def raw(self, frame: bytes) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(frame)
        self.process.stdin.flush()

    def read(self) -> dict[str, Any]:
        assert self.process.stdout is not None
        line = self.process.stdout.readline()
        if not line:
            stderr = b""
            if self.process.stderr is not None:
                stderr = self.process.stderr.read()
            raise AssertionError(
                f"MCP process exited {self.process.poll()}: {stderr.decode(errors='replace')}"
            )
        assert line.endswith(b"\n")
        return json.loads(line)

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        response = self.request("tools/call", {"name": name, "arguments": arguments})
        assert "error" not in response, response
        result = response["result"]
        assert result["content"] == [
            {
                "type": "text",
                "text": json.dumps(
                    result["structuredContent"],
                    ensure_ascii=False,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            }
        ]
        return result["structuredContent"]

    def close(self) -> None:
        if self.process.stdin is not None and not self.process.stdin.closed:
            self.process.stdin.close()
        self.process.wait(timeout=10)
        assert self.process.returncode == 0
        if self.process.stderr is not None:
            stderr = self.process.stderr.read().decode(errors="replace")
            assert "Traceback" not in stderr


@pytest.fixture
def mcp(tmp_path: Path) -> Generator[McpProcess, None, None]:
    client = McpProcess(tmp_path)
    initialized = client.request(
        "initialize",
        {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1.0"},
        },
    )
    assert initialized["result"]["protocolVersion"] == "2024-11-05"
    assert initialized["result"]["serverInfo"]["name"] == "bms-stats-toolkit"
    client.notify("notifications/initialized")
    yield client
    client.close()


def test_static_tool_list_matches_compact_spec_and_nine_kernel_enum(
    mcp: McpProcess,
) -> None:
    project = tomllib.loads(
        Path(__file__).resolve().parents[2].joinpath("pyproject.toml").read_text()
    )
    assert project["project"]["scripts"]["bms-stats-mcp"] == (
        "bms_stats_toolkit.mcp.server:main"
    )
    response = mcp.request("tools/list", {})
    tools = response["result"]["tools"]

    assert tuple(tool["name"] for tool in tools) == EXPECTED_MCP_TOOLS
    assert len({tool["name"] for tool in tools}) == len(tools)
    assert all(tool["inputSchema"]["additionalProperties"] is False for tool in tools)
    run_schema = next(
        tool["inputSchema"] for tool in tools if tool["name"] == "stats_run_tool"
    )
    assert tuple(run_schema["properties"]["tool_id"]["enum"]) == tuple(TOOL_HANDLERS)
    assert run_schema["properties"]["inputs"]["oneOf"] == [
        {"tool_id": tool_id, **schema}
        for tool_id, schema in run_schema["x-tool-input-schemas"].items()
    ]


def test_process_workflow_is_durable_and_field_equivalent(mcp: McpProcess) -> None:
    capabilities = mcp.call("stats_get_capabilities", {})
    assert capabilities["execution"]["durable_by_default"] is True

    workspace = mcp.call(
        "stats_create_workspace",
        {"name": "MCP workspace", "description": "stdio acceptance"},
    )
    assert workspace["workspace_id"].startswith("ws_")
    assert workspace["revision"] == 1
    assert (
        mcp.call("stats_get_workspace", {"workspace_id": workspace["workspace_id"]})
        == workspace
    )
    listed = mcp.call("stats_list_workspaces", {"offset": 0, "limit": 10})
    assert workspace in listed["workspaces"]

    imported = mcp.call(
        "stats_import_dataset",
        {
            "workspace_id": workspace["workspace_id"],
            "name": "MCP CSV",
            "filename": "measurements.csv",
            "encoding": "utf8",
            "content": "group,value\nA,1\nB,2\nA,3\n",
        },
    )
    version_id = imported["dataset_version_id"]
    preview = mcp.call(
        "stats_preview_dataset",
        {"dataset_version_id": version_id, "offset": 0, "limit": 2},
    )
    assert preview["total"] == 3
    assert len(preview["rows"]) == 2
    assert (
        mcp.call("stats_get_dataset", {"dataset_version_id": version_id})[
            "dataset_version_id"
        ]
        == version_id
    )

    completed = mcp.call(
        "stats_run_tool",
        {
            "schema_version": "1.0",
            "workspace_id": workspace["workspace_id"],
            "tool_id": "inference.one_sample_t",
            "inputs": {
                "values": [9, 10, 11, 12],
                "population_mean": 10,
                "alpha": 0.05,
            },
        },
    )
    assert completed["status"] == "completed"
    run_id = completed["run_id"]
    assert mcp.call("stats_get_run", {"run_id": run_id}) == completed

    artifacts = mcp.call(
        "stats_list_run_artifacts", {"run_id": run_id, "offset": 0, "limit": 100}
    )
    assert artifacts["artifacts"]
    assert all("relative_path" not in item for item in artifacts["artifacts"])
    artifact = mcp.call(
        "stats_export_artifact",
        {
            "run_id": run_id,
            "artifact_id": completed["storage_receipt"]["artifact_id"],
        },
    )
    assert artifact["artifact_id"] == completed["storage_receipt"]["artifact_id"]
    assert artifact["download_identity"]["artifact_id"] == artifact["artifact_id"]
    assert "relative_path" not in artifact

    rerun = mcp.call("stats_rerun", {"run_id": run_id})
    assert rerun["status"] == "completed"
    assert rerun["rerun_of_run_id"] == run_id
    history = mcp.call(
        "stats_list_runs",
        {"workspace_id": workspace["workspace_id"], "offset": 0, "limit": 10},
    )
    assert {item["run_id"] for item in history["runs"]} >= {
        run_id,
        rerun["run_id"],
    }

    rejected = mcp.call(
        "stats_run_tool",
        {
            "workspace_id": workspace["workspace_id"],
            "tool_id": "inference.one_sample_t",
            "inputs": {"values": [1, 1, 1], "population_mean": 1},
        },
    )
    assert rejected["status"] == "rejected"
    assert rejected["run_id"].startswith("run_")
    assert (
        mcp.call("stats_get_run", {"run_id": rejected["run_id"]})["status"]
        == "rejected"
    )


def test_protocol_and_hostile_errors_are_sanitized_and_process_survives(
    mcp: McpProcess,
) -> None:
    unknown_method = mcp.request("stats/unknown", {})
    assert unknown_method["error"]["code"] == -32601

    unknown_tool = mcp.request("tools/call", {"name": "stats_unknown", "arguments": {}})
    assert unknown_tool["error"]["code"] == -32602

    hostile_workspace = mcp.request(
        "tools/call",
        {
            "name": "stats_create_workspace",
            "arguments": {"name": "bad", "path": "/etc/passwd"},
        },
    )
    assert hostile_workspace["error"]["code"] == -32602

    hostile_import = mcp.request(
        "tools/call",
        {
            "name": "stats_import_dataset",
            "arguments": {
                "workspace_id": "ws_default",
                "name": "bad",
                "filename": "bad.csv",
                "encoding": "utf8",
                "content": "x\n1\n",
                "url": "https://example.invalid/data.csv",
            },
        },
    )
    assert hostile_import["error"]["code"] == -32602

    durable_rejection = mcp.call(
        "stats_run_tool",
        {
            "workspace_id": "ws_default",
            "tool_id": "inference.one_sample_t",
            "inputs": {"values": [1, 2], "population_mean": 1},
            "sql": "SELECT secret FROM private_table",
        },
    )
    assert durable_rejection["status"] == "rejected"
    assert durable_rejection["run_id"].startswith("run_")
    assert "SELECT" not in json.dumps(durable_rejection)

    mcp.raw(b"{not-json}\n")
    malformed = mcp.read()
    assert malformed["id"] is None
    assert malformed["error"]["code"] == -32700

    mcp.raw(b"{}\n")
    invalid_request = mcp.read()
    assert invalid_request["id"] is None
    assert invalid_request["error"]["code"] == -32600

    mcp.raw(b'{"jsonrpc":"2.0","id":999,"method":"ping","params":{"value":NaN}}\n')
    nonfinite = mcp.read()
    assert nonfinite["id"] is None
    assert nonfinite["error"]["code"] == -32700

    mcp.raw(b"x" * 70000 + b"\n")
    oversized = mcp.read()
    assert oversized["id"] is None
    assert oversized["error"]["code"] == -32700

    assert mcp.request("ping", {})["result"] == {}
    assert mcp.process.poll() is None
    serialized_errors = json.dumps(
        [
            unknown_method,
            unknown_tool,
            hostile_workspace,
            hostile_import,
            malformed,
            oversized,
        ]
    )
    assert "Traceback" not in serialized_errors
    assert str(mcp.state) not in serialized_errors


def test_stdio_runtime_writes_only_configured_state_roots(
    mcp: McpProcess, tmp_path: Path
) -> None:
    mcp.call(
        "stats_create_workspace",
        {"name": "Persistence boundary", "description": ""},
    )
    assert {item.name for item in tmp_path.iterdir()} <= {"state", "backups"}
    assert mcp.state.joinpath("stats-metadata.sqlite3").is_file()
    assert mcp.state.joinpath("stats-analytics.duckdb").is_file()
