from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import tomllib
from types import SimpleNamespace
from typing import Any, Generator
from urllib.error import URLError
from urllib.request import Request, urlopen

import pytest

from bms_stats_toolkit.config import Settings
from bms_stats_toolkit.execution import TOOL_CONTRACTS, TOOL_HANDLERS
from bms_stats_toolkit.mcp.server import (
    ApiResponseError,
    StdioMcpServer,
    _validate_schema,
    build_tool_definitions,
)


EXPECTED_TOOL_IDS = frozenset(TOOL_HANDLERS)
EXPECTED_MCP_TOOLS = (
    "stats_get_capabilities",
    "stats_create_workspace",
    "stats_list_workspaces",
    "stats_get_workspace",
    "stats_export_workspace",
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


class ApiProcess:
    def __init__(self, tmp_path: Path) -> None:
        self.state = tmp_path / "state"
        self.backups = tmp_path / "backups"
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = int(listener.getsockname()[1])
        self.base_url = f"http://127.0.0.1:{self.port}"
        environment = {
            **os.environ,
            "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "BMS_STATS_STATE_ROOT": str(self.state),
            "BMS_STATS_BACKUP_ROOT": str(self.backups),
            "BMS_STATS_MAX_UPLOAD_BYTES": "2000000",
            "BMS_STATS_MAX_EXECUTION_BODY_BYTES": "65536",
        }
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "--app-dir",
                str(Path(__file__).resolve().parents[2] / "src"),
                "bms_stats_toolkit.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--log-level",
                "warning",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
        )
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                stderr = self.process.stderr.read() if self.process.stderr else b""
                raise AssertionError(
                    f"API process exited {self.process.returncode}: "
                    f"{stderr.decode(errors='replace')}"
                )
            try:
                with urlopen(f"{self.base_url}/health/ready", timeout=0.5) as response:
                    if response.status == 200:
                        break
            except (TimeoutError, URLError):
                time.sleep(0.05)
        else:
            raise AssertionError("API process did not become ready")

    def json(self, method: str, path: str, payload: object | None = None) -> Any:
        body = None
        headers: dict[str, str] = {}
        if payload is not None:
            body = json.dumps(payload, separators=(",", ":")).encode()
            headers["Content-Type"] = "application/json"
        request = Request(
            f"{self.base_url}{path}", data=body, headers=headers, method=method
        )
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read())

    def close(self) -> None:
        self.process.terminate()
        self.process.wait(timeout=10)
        assert self.process.returncode in {0, -15}
        if self.process.stderr is not None:
            stderr = self.process.stderr.read().decode(errors="replace")
            assert "Traceback" not in stderr


class McpProcess:
    def __init__(self, api: ApiProcess) -> None:
        self.state = api.state
        self.backups = api.backups
        environment = {
            **os.environ,
            "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "BMS_STATS_STATE_ROOT": str(self.state),
            "BMS_STATS_BACKUP_ROOT": str(self.backups),
            "BMS_STATS_MAX_UPLOAD_BYTES": "256",
            "BMS_STATS_MAX_EXECUTION_BODY_BYTES": "65536",
            "BMS_STATS_API_BASE_URL": api.base_url,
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
def api(tmp_path: Path) -> Generator[ApiProcess, None, None]:
    owner = ApiProcess(tmp_path)
    yield owner
    owner.close()


@pytest.fixture
def mcp(api: ApiProcess) -> Generator[McpProcess, None, None]:
    client = McpProcess(api)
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


def test_stdio_and_rest_share_one_owner_and_exact_durable_ids(
    api: ApiProcess, mcp: McpProcess
) -> None:
    workspace = mcp.call(
        "stats_create_workspace",
        {"name": "Canonical REST owner", "description": "two-process acceptance"},
    )
    assert (
        api.json("GET", f"/api/v1/workspaces/{workspace['workspace_id']}") == workspace
    )
    completed = mcp.call(
        "stats_run_tool",
        {
            "schema_version": "1.0",
            "workspace_id": workspace["workspace_id"],
            "tool_id": "inference.one_sample_t",
            "inputs": {"values": [8, 9, 10, 11], "population_mean": 9},
        },
    )
    assert completed["status"] == "completed"
    durable = api.json("GET", f"/api/v1/runs/{completed['run_id']}")
    assert durable["run_id"] == completed["run_id"]
    assert durable["status"] == completed["status"]
    assert {item["artifact_id"] for item in durable["artifacts"]} == {
        item["artifact_id"] for item in completed["artifacts"]
    }


def test_loopback_client_ignores_proxy_environment_and_rejects_redirects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host_address = socket.gethostbyname(socket.gethostname())

    def start_server(
        *, redirect_to: str | None = None
    ) -> tuple[ThreadingHTTPServer, list[str]]:
        requests: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                requests.append(self.path)
                if redirect_to is not None:
                    self.send_response(302)
                    self.send_header("Location", redirect_to)
                    self.end_headers()
                    return
                payload = b'{"via":"unexpected-network-hop"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: object) -> None:
                return

        server = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, requests

    def unavailable_call(base_url: str) -> None:
        fake_api = SimpleNamespace(
            state=tmp_path / "state",
            backups=tmp_path / "backups",
            base_url=base_url,
        )
        client = McpProcess(fake_api)  # type: ignore[arg-type]
        try:
            initialized = client.request(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            )
            assert initialized["result"]["serverInfo"]["name"] == "bms-stats-toolkit"
            response = client.request(
                "tools/call", {"name": "stats_get_capabilities", "arguments": {}}
            )
            assert response["error"]["code"] == -32603
            assert response["error"]["message"] in {
                "Canonical Stats API is unavailable.",
                "Canonical Stats API could not complete the operation.",
            }
            assert host_address not in json.dumps(response)
            assert client.request("ping")["result"] == {}
            assert client.process.poll() is None
        finally:
            client.close()

    proxy, proxy_requests = start_server()
    try:
        proxy_url = f"http://{host_address}:{proxy.server_port}"
        monkeypatch.setenv("http_proxy", proxy_url)
        monkeypatch.setenv("HTTP_PROXY", proxy_url)
        monkeypatch.setenv("no_proxy", "")
        monkeypatch.setenv("NO_PROXY", "")
        unavailable_call("http://127.0.0.1:9")
        assert proxy_requests == []
    finally:
        proxy.shutdown()
        proxy.server_close()

    for name in ("http_proxy", "HTTP_PROXY", "no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    sink, sink_requests = start_server()
    redirect, redirect_requests = start_server(
        redirect_to=f"http://{host_address}:{sink.server_port}/sink"
    )
    try:
        unavailable_call(f"http://127.0.0.1:{redirect.server_port}")
        assert redirect_requests == ["/api/v1/capabilities"]
        assert sink_requests == []
    finally:
        redirect.shutdown()
        redirect.server_close()
        sink.shutdown()
        sink.server_close()


def test_static_tool_list_matches_compact_spec_and_executable_registry(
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
    run_schema = next(
        tool["inputSchema"] for tool in tools if tool["name"] == "stats_run_tool"
    )
    branches = run_schema["oneOf"]
    assert len(branches) == 2 * len(EXPECTED_TOOL_IDS)
    assert {
        branch["properties"]["tool_id"]["const"] for branch in branches
    } == EXPECTED_TOOL_IDS
    authority_shapes: dict[str, set[str]] = {
        tool_id: set() for tool_id in EXPECTED_TOOL_IDS
    }
    for branch in branches:
        tool_id = branch["properties"]["tool_id"]["const"]
        assert branch["additionalProperties"] is False
        assert "tool_id" in branch["required"]
        if "inputs" in branch["properties"]:
            authority_shapes[tool_id].add("inline")
            assert "inputs" in branch["required"]
            assert "dataset_version_id" not in branch["properties"]
            assert (
                branch["properties"]["inputs"]
                == TOOL_CONTRACTS[tool_id]["request_schema"]
            )
        else:
            authority_shapes[tool_id].add("dataset")
            assert {"dataset_version_id", "variables"} <= set(branch["required"])
            assert "inputs" not in branch["properties"]
    assert all(shapes == {"inline", "dataset"} for shapes in authority_shapes.values())
    history_schema = next(
        tool["inputSchema"] for tool in tools if tool["name"] == "stats_list_runs"
    )
    for name in ("created_from", "created_to"):
        assert history_schema["properties"][name] == {
            "type": "string",
            "maxLength": 27,
            "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$",
        }


def test_all_run_branches_validate_and_cross_tool_inputs_fail_closed(
    mcp: McpProcess,
) -> None:
    tool_ids = tuple(TOOL_HANDLERS)
    for tool_id in tool_ids:
        validated = mcp.call(
            "stats_validate_run",
            {
                "tool_id": tool_id,
                "inputs": TOOL_CONTRACTS[tool_id]["example_request"],
            },
        )
        assert validated["valid"] is True
        assert validated["normalized_request"]["tool_id"] == tool_id

    foreign_examples = [
        TOOL_CONTRACTS[tool_ids[(index + 1) % len(tool_ids)]]["example_request"]
        for index in range(len(tool_ids))
    ]
    for tool_id, foreign_inputs in zip(tool_ids, foreign_examples, strict=True):
        mismatch = mcp.request(
            "tools/call",
            {
                "name": "stats_run_tool",
                "arguments": {"tool_id": tool_id, "inputs": foreign_inputs},
            },
        )
        assert mismatch["error"]["code"] == -32602, tool_id
        assert mismatch["error"]["data"]["code"] == "validation_error"


def test_mcp_executes_and_reruns_expanded_deterministic_bootstrap(
    mcp: McpProcess,
) -> None:
    request = TOOL_CONTRACTS["inference.bootstrap_interval"]["example_request"]
    completed = mcp.call(
        "stats_run_tool",
        {
            "schema_version": "1.0",
            "workspace_id": "ws_default",
            "tool_id": "inference.bootstrap_interval",
            "inputs": request,
        },
    )
    assert completed["status"] == "completed"
    assert completed["result"]["method"] == "scipy_bootstrap_interval"
    assert completed["result"]["seed"] == request["seed"]
    rerun = mcp.call("stats_rerun", {"run_id": completed["run_id"]})
    assert rerun["status"] == "completed"
    assert rerun["result"] == completed["result"]
    assert rerun["rerun_of_run_id"] == completed["run_id"]


def test_mcp_rejects_mixed_inline_and_dataset_authority_before_rest_admission(
    mcp: McpProcess,
) -> None:
    mixed = {
        "workspace_id": "ws_default",
        "dataset_version_id": "dsv_conflicting_authority",
        "tool_id": "inference.one_sample_t",
        "inputs": {"values": [9, 10, 11], "population_mean": 10},
        "variables": {"values": ["col_values"]},
    }

    for tool_name in ("stats_validate_run", "stats_run_tool"):
        response = mcp.request("tools/call", {"name": tool_name, "arguments": mixed})
        assert response["error"]["code"] == -32602
        assert response["error"]["data"]["code"] == "validation_error"

    assert mcp.call("stats_list_runs", {"offset": 0, "limit": 10})["runs"] == []


def test_mcp_get_run_preserves_canonical_rest_corruption_failure(
    tmp_path: Path,
) -> None:
    class CorruptRunApi:
        def request(self, method: str, path: str, **kwargs: object) -> object:
            assert method == "GET"
            assert path == "/api/v1/runs/run_corrupt"
            raise ApiResponseError(
                409,
                {
                    "detail": "run evidence is unavailable",
                    "code": "run_evidence_corrupt",
                },
            )

    settings = Settings.from_root(tmp_path / "state", backup_root=tmp_path / "backups")
    server = StdioMcpServer(settings, CorruptRunApi())  # type: ignore[arg-type]
    response = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "stats_get_run",
                "arguments": {"run_id": "run_corrupt"},
            },
        }
    )

    assert response == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {
            "code": -32603,
            "message": "Canonical run evidence is corrupt.",
            "data": {"code": "run_evidence_corrupt"},
        },
    }


def test_transform_schema_matches_the_dataset_runtime_contract() -> None:
    settings = Settings.from_root(Path("/tmp/unused-stats-contract"))
    operation_schema = next(
        item["inputSchema"]["properties"]["operation"]
        for item in build_tool_definitions(settings)
        if item["name"] == "stats_transform_dataset"
    )
    valid_operations = {
        "filter": {
            "type": "filter",
            "column_id": "col_a",
            "operator": "eq",
            "value": 1,
        },
        "filter_is_null": {
            "type": "filter",
            "column_id": "col_a",
            "operator": "is_null",
        },
        "filter_not_null": {
            "type": "filter",
            "column_id": "col_a",
            "operator": "not_null",
        },
        "filter_in": {
            "type": "filter",
            "column_id": "col_a",
            "operator": "in",
            "value": [1, 2],
        },
        "select": {"type": "select", "column_ids": ["col_a"]},
        "rename": {"type": "rename", "mapping": {"col_a": "renamed"}},
        "derive": {
            "type": "derive",
            "left_column_id": "col_a",
            "operator": "add",
            "value": 1,
            "name": "derived",
        },
        "sort": {"type": "sort", "column_ids": ["col_a"]},
        "cast": {"type": "cast", "column_id": "col_a", "target_type": "float"},
        "recode": {"type": "recode", "column_id": "col_a", "mapping": {"a": "b"}},
        "impute": {
            "type": "impute",
            "column_id": "col_a",
            "method": "value",
            "value": 0,
        },
        "aggregate": {
            "type": "aggregate",
            "metrics": [{"name": "mean_a", "column_id": "col_a", "function": "mean"}],
        },
        "group_aggregate": {
            "type": "group_aggregate",
            "group_by": ["col_group"],
            "metrics": [{"name": "mean_a", "column_id": "col_a", "function": "mean"}],
        },
        "melt": {"type": "melt", "value_vars": ["col_a"]},
        "pivot": {
            "type": "pivot",
            "columns": "col_group",
            "values": "col_a",
            "function": "mean",
        },
        "bin": {"type": "bin", "column_id": "col_a", "boundaries": [0, 1, 2]},
        "date_part": {
            "type": "date_part",
            "column_id": "col_date",
            "part": "dayofweek",
        },
        "sample_n": {"type": "sample", "seed": 7, "n": 1},
        "sample_fraction": {"type": "sample", "seed": 7, "fraction": 0.5},
        "append": {"type": "append", "right_version_id": "dsv_right"},
        "join": {
            "type": "join",
            "right_version_id": "dsv_right",
            "left_on": ["col_a"],
            "right_on": ["col_b"],
        },
    }
    for name, operation in valid_operations.items():
        _validate_schema(operation_schema, operation, path=name)

    unsupported = (
        {"type": "impute", "column_id": "col_a", "method": "constant", "value": 0},
        {"type": "bin", "column_id": "col_a", "bins": 4},
        {"type": "date_part", "column_id": "col_a", "part": "weekday"},
        {"type": "date_part", "column_id": "col_a", "part": "quarter"},
        {"type": "filter", "column_id": "col_a", "operator": "not_in", "value": [1]},
        {"type": "filter", "column_id": "col_a", "operator": "contains", "value": "x"},
        {"type": "filter", "column_id": "col_a", "operator": "in", "value": 1},
        {"type": "sample", "seed": 1, "n": 1, "fraction": 0.5},
    )
    for operation in unsupported:
        with pytest.raises(ValueError):
            _validate_schema(operation_schema, operation, path="unsupported")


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
    schema = mcp.call("stats_get_dataset_schema", {"dataset_version_id": version_id})
    value_column = next(
        item["column_id"]
        for item in schema["columns"]
        if item["display_name"] == "value"
    )

    dataset_run = mcp.call(
        "stats_run_tool",
        {
            "schema_version": "1.0",
            "workspace_id": workspace["workspace_id"],
            "dataset_version_id": version_id,
            "tool_id": "inference.one_sample_t",
            "variables": {"values": [value_column]},
            "parameters": {"population_mean": 2},
        },
    )
    assert dataset_run["status"] == "completed"
    assert dataset_run["dataset_version_id"] == version_id
    assert dataset_run["request"]["dataset_version_id"] == version_id
    assert "inputs" not in dataset_run["request"]
    dataset_rerun = mcp.call("stats_rerun", {"run_id": dataset_run["run_id"]})
    assert dataset_rerun["status"] == "completed"
    assert dataset_rerun["rerun_of_run_id"] == dataset_run["run_id"]
    assert dataset_rerun["dataset_version_id"] == version_id
    assert dataset_rerun["request"] == dataset_run["request"]
    assert "inputs" not in dataset_rerun["request"]
    assert dataset_rerun["provenance"] == dataset_run["provenance"]

    filtered = mcp.call(
        "stats_transform_dataset",
        {
            "dataset_version_id": version_id,
            "operation": {
                "type": "filter",
                "column_id": value_column,
                "operator": "in",
                "value": [1, 3],
            },
        },
    )
    assert filtered["shape"]["rows"] == 2
    scalar_in = mcp.request(
        "tools/call",
        {
            "name": "stats_transform_dataset",
            "arguments": {
                "dataset_version_id": version_id,
                "operation": {
                    "type": "filter",
                    "column_id": value_column,
                    "operator": "in",
                    "value": 1,
                },
            },
        },
    )
    assert scalar_in["error"]["code"] == -32602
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

    exported_workspace = mcp.call(
        "stats_export_workspace", {"workspace_id": workspace["workspace_id"]}
    )
    assert exported_workspace["workspace_id"] == workspace["workspace_id"]
    assert (
        exported_workspace["download_identity"]["artifact_id"]
        == exported_workspace["artifact_id"]
    )
    assert "path" not in json.dumps(exported_workspace).lower()

    rerun = mcp.call("stats_rerun", {"run_id": run_id})
    assert rerun["status"] == "completed"
    assert rerun["rerun_of_run_id"] == run_id
    unfiltered_history = mcp.call(
        "stats_list_runs",
        {
            "workspace_id": workspace["workspace_id"],
            "offset": 0,
            "limit": 10,
        },
    )
    completed_summary = next(
        item for item in unfiltered_history["runs"] if item["run_id"] == run_id
    )
    history = mcp.call(
        "stats_list_runs",
        {
            "workspace_id": workspace["workspace_id"],
            "created_from": completed_summary["created_at"],
            "created_to": completed_summary["created_at"],
            "offset": 0,
            "limit": 10,
        },
    )
    assert [item["run_id"] for item in history["runs"]] == [run_id]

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

    schema_rejection = mcp.request(
        "tools/call",
        {
            "name": "stats_run_tool",
            "arguments": {
                "workspace_id": "ws_default",
                "tool_id": "inference.one_sample_t",
                "inputs": {"values": [1, 2], "population_mean": 1},
                "sql": "SELECT secret FROM private_table",
            },
        },
    )
    assert schema_rejection["error"]["code"] == -32602
    assert schema_rejection["error"]["data"]["code"] == "validation_error"
    assert "SELECT" not in json.dumps(schema_rejection)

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
