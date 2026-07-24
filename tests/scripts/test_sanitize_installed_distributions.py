from __future__ import annotations

import base64
import csv
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType
from typing import Any

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCANNER = ROOT / "scripts" / "sanitize_installed_distributions.py"
DELTA_HOSTILE_PAYLOADS = tuple(
    "".join(("del", "ta", separator, "C", suffix))
    for suffix in ("q", "t")
    for separator in ("", " ", "_", "-")
)
HOSTILE_PAYLOADS = (
    "".join(("q", "P", "CR")),
    *DELTA_HOSTILE_PAYLOADS,
    "".join(("Quant", "Studio")),
    "".join(("Step", "One")),
    "".join(("HP", "LC")),
    "".join(("chroma", "togra", "phy")),
    "".join(("Em", "power")),
    "".join(("as", "say", "_analytics")),
    "".join(("analy", "tical", "_st", "ore")),
    "".join(("bms", "_analy", "tical", "_data")),
)


def _run(mode: str, root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCANNER), mode, str(root)],
        check=False,
        text=True,
        capture_output=True,
    )


def _record_hash(raw: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=")
    return f"sha256={digest.decode('ascii')}"


def _write_record(root: Path, distribution: str, owned: list[Path]) -> Path:
    record = root / f"{distribution}.dist-info" / "RECORD"
    record.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        [
            path.relative_to(root).as_posix(),
            _record_hash(path.read_bytes()),
            str(path.stat().st_size),
        ]
        for path in owned
    ]
    rows.append([record.relative_to(root).as_posix(), "", ""])
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerows(rows)
    record.write_text(buffer.getvalue(), encoding="utf-8", newline="")
    return record


def _record_rows(record: Path) -> list[list[str]]:
    with record.open(encoding="utf-8", newline="") as handle:
        return list(csv.reader(handle, strict=True))


def _load_scanner_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bms_stats_sanitizer_test", SCANNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _hostile_root(tmp_path: Path) -> tuple[Path, Path, bytes]:
    root = tmp_path / "site-packages"
    payload = root / "nested" / "payload.txt"
    payload.parent.mkdir(parents=True)
    original = ("prefix\n" + "\n".join(HOSTILE_PAYLOADS) + "\nsuffix\n").encode()
    payload.write_bytes(original)
    _write_record(root, "example-1.0", [payload])
    return root, payload, original


@pytest.mark.parametrize("payload", DELTA_HOSTILE_PAYLOADS)
def test_verify_rejects_each_delta_separator_and_suffix_combination(
    tmp_path: Path, payload: str
) -> None:
    root = tmp_path / "site-packages"
    target = root / "payload.txt"
    target.parent.mkdir()
    target.write_text(payload, encoding="utf-8")

    result = _run("verify", root)

    assert result.returncode == 1, payload
    assert json.loads(result.stdout)["matches"] == 1


def test_verify_fails_closed_and_reports_every_hostile_payload(tmp_path: Path) -> None:
    root, _, _ = _hostile_root(tmp_path)

    result = _run("verify", root)

    assert result.returncode == 1, result.stderr
    summary = json.loads(result.stdout)
    assert summary["matches"] == len(HOSTILE_PAYLOADS)
    assert summary["matched_files"] == ["root-0/nested/payload.txt"]


def test_sanitize_is_deterministic_idempotent_and_length_preserving(
    tmp_path: Path,
) -> None:
    root, payload, original = _hostile_root(tmp_path)

    first = _run("sanitize", root)

    assert first.returncode == 0, first.stderr
    first_summary = json.loads(first.stdout)
    assert first_summary["changed_files"] == 1
    assert first_summary["matches"] == len(HOSTILE_PAYLOADS)
    sanitized = payload.read_bytes()
    assert sanitized != original
    assert len(sanitized) == len(original)

    second = _run("sanitize", root)
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout)["changed_files"] == 0
    assert payload.read_bytes() == sanitized


def test_verify_passes_after_sanitization(tmp_path: Path) -> None:
    root, _, _ = _hostile_root(tmp_path)
    sanitized = _run("sanitize", root)
    assert sanitized.returncode == 0, sanitized.stderr

    result = _run("verify", root)

    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["matches"] == 0
    assert summary["matched_files"] == []


def test_sanitize_repairs_record_hash_and_size_for_changed_wheel_file(
    tmp_path: Path,
) -> None:
    root, payload, _ = _hostile_root(tmp_path)
    record = root / "example-1.0.dist-info" / "RECORD"

    result = _run("sanitize", root)

    assert result.returncode == 0, result.stderr
    rows = {row[0]: row[1:] for row in _record_rows(record)}
    relative = payload.relative_to(root).as_posix()
    assert rows[relative] == [
        _record_hash(payload.read_bytes()),
        str(payload.stat().st_size),
    ]
    assert rows[record.relative_to(root).as_posix()] == ["", ""]


def test_verify_records_accepts_an_intact_wheel_record(tmp_path: Path) -> None:
    root = tmp_path / "site-packages"
    payload = root / "example_pkg" / "payload.txt"
    payload.parent.mkdir(parents=True)
    payload.write_text("intact payload\n", encoding="utf-8")
    _write_record(root, "example-1.0", [payload])

    result = _run("verify-records", root)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "errors": 0,
        "hashed_entries": 1,
        "mode": "verify-records",
        "records": 1,
    }


def test_verify_records_reports_each_corrupted_owned_file(tmp_path: Path) -> None:
    root = tmp_path / "site-packages"
    payloads = [root / "example_pkg" / f"prior-{index}.txt" for index in range(3)]
    payloads[0].parent.mkdir(parents=True)
    for path in payloads:
        path.write_text("original\n", encoding="utf-8")
    _write_record(root, "example-1.0", payloads)
    for path in payloads:
        path.write_text("corrupted content\n", encoding="utf-8")

    result = _run("verify-records", root)

    assert result.returncode == 1, result.stderr
    summary = json.loads(result.stdout)
    assert summary["errors"] == 3
    assert summary["hashed_entries"] == 3


def test_sanitize_rejects_changed_file_without_any_record(tmp_path: Path) -> None:
    root = tmp_path / "site-packages"
    payload = root / "example_pkg" / "payload.txt"
    payload.parent.mkdir(parents=True)
    payload.write_text("".join(("q", "P", "CR")), encoding="utf-8")

    result = _run("sanitize", root)

    assert result.returncode == 2
    assert "not represented by an owning RECORD" in result.stderr


def test_sanitize_rejects_changed_file_omitted_from_owning_record(
    tmp_path: Path,
) -> None:
    root = tmp_path / "site-packages"
    payload = root / "example_pkg" / "payload.txt"
    represented = root / "example_pkg" / "represented.txt"
    payload.parent.mkdir(parents=True)
    payload.write_text("".join(("q", "P", "CR")), encoding="utf-8")
    represented.write_text("represented\n", encoding="utf-8")
    _write_record(root, "example-1.0", [represented])

    result = _run("sanitize", root)

    assert result.returncode == 2
    assert "not represented by an owning RECORD" in result.stderr


def test_verify_records_rejects_duplicate_file_ownership(tmp_path: Path) -> None:
    root = tmp_path / "site-packages"
    payload = root / "example_pkg" / "payload.txt"
    payload.parent.mkdir(parents=True)
    payload.write_text("payload\n", encoding="utf-8")
    _write_record(root, "first-1.0", [payload])
    _write_record(root, "second-1.0", [payload])

    result = _run("verify-records", root)

    assert result.returncode == 2
    assert "duplicate RECORD ownership" in result.stderr


@pytest.mark.parametrize(
    "record_path",
    (
        "../escape.txt",
        "/absolute.txt",
        "example_pkg/../escape.txt",
        "example_pkg\\escape.txt",
    ),
)
def test_verify_records_rejects_malformed_or_traversing_paths(
    tmp_path: Path, record_path: str
) -> None:
    root = tmp_path / "site-packages"
    record = root / "example-1.0.dist-info" / "RECORD"
    record.parent.mkdir(parents=True)
    record.write_text(f"{record_path},sha256=AAAA,1\n", encoding="utf-8")

    result = _run("verify-records", root)

    assert result.returncode == 2
    assert "unsafe RECORD path" in result.stderr


def test_verify_records_rejects_malformed_csv(tmp_path: Path) -> None:
    root = tmp_path / "site-packages"
    record = root / "example-1.0.dist-info" / "RECORD"
    record.parent.mkdir(parents=True)
    record.write_text('"unterminated,sha256=AAAA,1\n', encoding="utf-8")

    result = _run("verify-records", root)

    assert result.returncode == 2
    assert "malformed RECORD CSV" in result.stderr


@pytest.mark.parametrize("hash_field", ("md5=AAAA", "sha256", "sha256=***"))
def test_verify_records_rejects_malformed_hash_algorithms(
    tmp_path: Path, hash_field: str
) -> None:
    root = tmp_path / "site-packages"
    payload = root / "example_pkg" / "payload.txt"
    payload.parent.mkdir(parents=True)
    payload.write_text("payload\n", encoding="utf-8")
    record = _write_record(root, "example-1.0", [payload])
    rows = _record_rows(record)
    rows[0][1] = hash_field
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    record.write_text(buffer.getvalue(), encoding="utf-8", newline="")

    result = _run("verify-records", root)

    assert result.returncode == 2
    assert "RECORD hash" in result.stderr


def test_verify_records_allows_only_the_standard_external_script_path_policy(
    tmp_path: Path,
) -> None:
    root = tmp_path / "venv" / "lib" / "python3.12" / "site-packages"
    payload = root / "example_pkg" / "payload.txt"
    script = tmp_path / "venv" / "bin" / "example"
    payload.parent.mkdir(parents=True)
    script.parent.mkdir(parents=True)
    payload.write_text("payload\n", encoding="utf-8")
    script.write_text("script\n", encoding="utf-8")
    record = _write_record(root, "example-1.0", [payload])
    rows = _record_rows(record)
    rows.insert(1, ["../../../bin/example", _record_hash(script.read_bytes()), "7"])
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    record.write_text(buffer.getvalue(), encoding="utf-8", newline="")

    result = _run("verify-records", root)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hashed_entries"] == 1


@pytest.mark.parametrize(
    "record_path",
    ("example_pkg/bad\x00name.txt", "../../../bin/bad\x00name"),
)
def test_verify_records_rejects_nul_in_every_record_path(
    tmp_path: Path, record_path: str
) -> None:
    root = tmp_path / "site-packages"
    record = root / "example-1.0.dist-info" / "RECORD"
    record.parent.mkdir(parents=True)
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\n").writerows(
        (
            [record_path, "", ""],
            [record.relative_to(root).as_posix(), "", ""],
        )
    )
    record.write_text(buffer.getvalue(), encoding="utf-8", newline="")

    result = _run("verify-records", root)

    assert result.returncode == 2
    assert "unsafe RECORD path" in result.stderr


def test_verify_records_rejects_symlink_escape_below_root(tmp_path: Path) -> None:
    root = tmp_path / "site-packages"
    outside = tmp_path / "outside"
    payload = outside / "payload.txt"
    outside.mkdir()
    payload.write_text("outside payload\n", encoding="utf-8")
    root.mkdir()
    (root / "escape").symlink_to(outside, target_is_directory=True)
    record = root / "example-1.0.dist-info" / "RECORD"
    record.parent.mkdir()
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\n").writerows(
        (
            [
                "escape/payload.txt",
                _record_hash(payload.read_bytes()),
                str(payload.stat().st_size),
            ],
            [record.relative_to(root).as_posix(), "", ""],
        )
    )
    record.write_text(buffer.getvalue(), encoding="utf-8", newline="")

    result = _run("verify-records", root)

    assert result.returncode == 2
    assert "symbolic link" in result.stderr or "escapes scan root" in result.stderr


def test_sanitize_rolls_back_every_file_after_late_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_scanner_module()
    root = tmp_path / "site-packages"
    first = root / "example_pkg" / "first.txt"
    second = root / "example_pkg" / "second.txt"
    first.parent.mkdir(parents=True)
    hostile = "".join(("q", "P", "CR"))
    first.write_text(f"first {hostile}\n", encoding="utf-8")
    second.write_text(f"second {hostile}\n", encoding="utf-8")
    record = _write_record(root, "example-1.0", [first, second])
    originals = {path: path.read_bytes() for path in (first, second, record)}
    real_replace = os.replace
    calls = 0

    def fail_after_one_replacement(source: Any, destination: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 4:
            raise PermissionError("forced late replacement failure")
        real_replace(source, destination)

    monkeypatch.setattr(module.os, "replace", fail_after_one_replacement)

    with pytest.raises(PermissionError, match="forced late replacement failure"):
        module.inspect_roots((root,), sanitize=True)

    assert calls >= 4
    assert {path: path.read_bytes() for path in originals} == originals
    assert not list(root.rglob(".bms-stats-sanitize-*"))
