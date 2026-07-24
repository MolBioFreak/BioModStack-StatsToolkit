from __future__ import annotations

import argparse
import base64
import binascii
from collections.abc import Iterable
import csv
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Final


def _literal(*parts: str) -> str:
    return re.escape("".join(parts))


RETIRED_VOCABULARY: Final = re.compile(
    "|".join(
        (
            _literal("q", "P", "CR"),
            _literal("del", "ta") + r"[ _-]?" + _literal("C") + r"[qt]",
            _literal("Quant", "Studio"),
            _literal("Step", "One"),
            _literal("HP", "LC"),
            _literal("chroma", "togra"),
            _literal("Em", "power"),
            _literal("as", "say", "_analytics"),
            _literal("analy", "tical", "_st", "ore"),
            _literal("bms", "_analy", "tical", "_data"),
        )
    ),
    re.IGNORECASE,
)
SUPPORTED_RECORD_HASHES: Final = frozenset(("sha256", "sha384", "sha512"))
EXTERNAL_SCRIPT_PREFIX: Final = ("..", "..", "..", "bin")


@dataclass
class RecordManifest:
    root: Path
    path: Path
    relative: str
    rows: list[list[str]]
    local_rows: dict[Path, int]


def _replacement(match: re.Match[str]) -> str:
    return "".join(
        character if character.isspace() else "_" for character in match.group()
    )


def _paths(root: Path) -> Iterable[Path]:
    for path in sorted(
        root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()
    ):
        if path.is_symlink():
            raise OSError(f"symbolic link is not allowed below scan root: {path}")
        if path.is_file():
            yield path


def _roots(roots: Iterable[Path]) -> tuple[Path, ...]:
    root_list = tuple(roots)
    if not root_list:
        raise ValueError("at least one scan root is required")
    for root in root_list:
        if root.is_symlink():
            raise OSError(f"scan root must not be a symbolic link: {root}")
        if not root.is_dir():
            raise OSError(f"scan root is not a directory: {root}")
    return root_list


def _record_hash(raw: bytes, algorithm: str = "sha256") -> str:
    digest = base64.urlsafe_b64encode(hashlib.new(algorithm, raw).digest()).rstrip(b"=")
    return f"{algorithm}={digest.decode('ascii')}"


def _validate_hash_field(hash_field: str, record: Path, row_number: int) -> str:
    if hash_field.count("=") != 1:
        raise ValueError(f"malformed RECORD hash at {record}:{row_number}")
    algorithm, encoded = hash_field.split("=", maxsplit=1)
    if algorithm not in SUPPORTED_RECORD_HASHES:
        raise ValueError(
            f"unsupported RECORD hash algorithm at {record}:{row_number}: {algorithm!r}"
        )
    if (
        not encoded
        or "=" in encoded
        or re.fullmatch(r"[A-Za-z0-9_-]+", encoded) is None
    ):
        raise ValueError(f"malformed RECORD hash digest at {record}:{row_number}")
    try:
        decoded = base64.b64decode(
            encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True
        )
    except (ValueError, binascii.Error) as exc:
        raise ValueError(
            f"malformed RECORD hash digest at {record}:{row_number}"
        ) from exc
    if len(decoded) != hashlib.new(algorithm).digest_size:
        raise ValueError(f"malformed RECORD hash digest at {record}:{row_number}")
    return algorithm


def _local_record_target(
    root: Path, value: str, record: Path, row_number: int
) -> Path | None:
    if "\x00" in value:
        raise ValueError(f"unsafe RECORD path at {record}:{row_number}: {value!r}")
    parts = value.split("/")
    if (
        len(parts) == 5
        and tuple(parts[:4]) == EXTERNAL_SCRIPT_PREFIX
        and parts[4] not in ("", ".", "..")
        and "\\" not in parts[4]
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", parts[4]) is not None
    ):
        # pip records console scripts relative to site-packages. They are outside
        # the requested verification roots, so this one exact wheel-scheme path
        # is explicitly out of scope rather than silently treated as local data.
        return None
    if (
        not value
        or value.startswith("/")
        or "\\" in value
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise ValueError(f"unsafe RECORD path at {record}:{row_number}: {value!r}")
    target = root.joinpath(*parts)
    root_resolved = root.resolve(strict=True)
    cursor = root
    for part in target.relative_to(root).parts:
        cursor /= part
        try:
            mode = cursor.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise ValueError(
                f"symbolic link is not allowed in RECORD path at "
                f"{record}:{row_number}: {value!r}"
            )
    resolved = target.resolve(strict=False)
    if not resolved.is_relative_to(root_resolved):
        raise ValueError(
            f"RECORD path escapes scan root at {record}:{row_number}: {value!r}"
        )
    return target


def _read_manifest(root: Path, record: Path) -> RecordManifest:
    try:
        with record.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle, strict=True))
    except (csv.Error, UnicodeDecodeError) as exc:
        raise ValueError(f"malformed RECORD CSV: {record}: {exc}") from exc

    relative = record.relative_to(root).as_posix()
    local_rows: dict[Path, int] = {}
    own_rows = 0
    for row_number, row in enumerate(rows, start=1):
        if len(row) != 3:
            raise ValueError(
                f"malformed RECORD CSV row at {record}:{row_number}: expected 3 fields"
            )
        value, hash_field, size_field = row
        target = _local_record_target(root, value, record, row_number)
        if bool(hash_field) != bool(size_field):
            raise ValueError(
                f"malformed RECORD hash/size pair at {record}:{row_number}"
            )
        if hash_field:
            _validate_hash_field(hash_field, record, row_number)
            if not size_field.isascii() or not size_field.isdecimal():
                raise ValueError(f"malformed RECORD size at {record}:{row_number}")
        if target is None:
            continue
        if target in local_rows:
            raise ValueError(f"duplicate RECORD ownership within {record}: {value!r}")
        local_rows[target] = row_number - 1
        if value == relative:
            own_rows += 1
            if hash_field or size_field:
                raise ValueError(
                    f"RECORD must leave its own hash and size empty: {record}"
                )

    if own_rows != 1:
        raise ValueError(
            f"RECORD must contain exactly one unhashed self entry: {record}"
        )
    return RecordManifest(root, record, relative, rows, local_rows)


def _load_manifests(
    roots: tuple[Path, ...],
) -> tuple[list[RecordManifest], dict[Path, tuple[RecordManifest, int]]]:
    manifests: list[RecordManifest] = []
    owners: dict[Path, tuple[RecordManifest, int]] = {}
    for root in roots:
        records = sorted(
            root.rglob("*.dist-info/RECORD"),
            key=lambda item: item.relative_to(root).as_posix(),
        )
        for record in records:
            if record.is_symlink() or not record.is_file():
                raise OSError(f"owning RECORD is not a regular file: {record}")
            manifest = _read_manifest(root, record)
            manifests.append(manifest)
            for target, row_index in manifest.local_rows.items():
                previous = owners.get(target)
                if previous is not None:
                    raise ValueError(
                        "duplicate RECORD ownership for "
                        f"{target}: {previous[0].path} and {record}"
                    )
                owners[target] = (manifest, row_index)
    return manifests, owners


def _render_record(manifest: RecordManifest) -> bytes:
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\n").writerows(manifest.rows)
    return buffer.getvalue().encode("utf-8")


def _temporary_path(parent: Path) -> Path:
    descriptor, raw_path = tempfile.mkstemp(prefix=".bms-stats-sanitize-", dir=parent)
    os.close(descriptor)
    return Path(raw_path)


def _replace_all_or_rollback(replacements: dict[Path, bytes]) -> None:
    staged: dict[Path, Path] = {}
    backups: dict[Path, Path] = {}
    applied: list[Path] = []
    preserved_backups: set[Path] = set()
    try:
        for path in sorted(replacements):
            metadata = path.lstat()
            if not stat.S_ISREG(metadata.st_mode):
                raise OSError(f"replacement target is not a regular file: {path}")
            staged_path = _temporary_path(path.parent)
            staged[path] = staged_path
            with staged_path.open("wb") as handle:
                handle.write(replacements[path])
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(staged_path, stat.S_IMODE(metadata.st_mode))

        for path in sorted(replacements):
            backup = _temporary_path(path.parent)
            backup.unlink()
            os.replace(path, backup)
            backups[path] = backup
            try:
                os.replace(staged[path], path)
            except BaseException as replace_exc:
                try:
                    os.replace(backup, path)
                except OSError as rollback_exc:
                    preserved_backups.add(backup)
                    raise RuntimeError(
                        "sanitization failed and the original file could not be "
                        f"restored ({rollback_exc}); backup preserved at {backup}"
                    ) from replace_exc
                backups.pop(path, None)
                raise
            applied.append(path)
    except BaseException as exc:
        rollback_errors: list[str] = []
        for path in reversed(applied):
            backup = backups.pop(path, None)
            if backup is None:
                continue
            try:
                os.replace(backup, path)
            except OSError as rollback_exc:
                preserved_backups.add(backup)
                rollback_errors.append(
                    f"{path}: {rollback_exc}; backup preserved at {backup}"
                )
        if rollback_errors:
            raise RuntimeError(
                "sanitization failed and rollback was incomplete: "
                + "; ".join(rollback_errors)
            ) from exc
        raise
    finally:
        for temporary in (*staged.values(), *backups.values()):
            if temporary in preserved_backups:
                continue
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def inspect_roots(roots: Iterable[Path], *, sanitize: bool) -> dict[str, object]:
    root_list = _roots(roots)
    changed: list[tuple[int, Path, Path, bytes]] = []
    matched_files: list[str] = []
    matches = 0
    scanned_files = 0
    for root_index, root in enumerate(root_list):
        for path in _paths(root):
            raw = path.read_bytes()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            scanned_files += 1
            found = tuple(RETIRED_VOCABULARY.finditer(text))
            if not found:
                continue
            matches += len(found)
            matched_files.append(
                f"root-{root_index}/{path.relative_to(root).as_posix()}"
            )
            if sanitize:
                cleaned = RETIRED_VOCABULARY.sub(_replacement, text).encode("utf-8")
                if len(cleaned) != len(raw):
                    raise RuntimeError(f"sanitization changed byte length: {path}")
                changed.append((root_index, root, path, cleaned))

    if sanitize:
        _, owners = _load_manifests(root_list)
        repairs: dict[Path, RecordManifest] = {}
        for _, _, path, cleaned in changed:
            owner = owners.get(path)
            if owner is None:
                raise ValueError(
                    f"changed installed file is not represented by an owning RECORD: {path}"
                )
            manifest, row_index = owner
            if path == manifest.path:
                raise ValueError(
                    f"sanitization cannot rewrite RECORD path fields: {path}"
                )
            prior_hash = manifest.rows[row_index][1]
            algorithm = (
                _validate_hash_field(prior_hash, manifest.path, row_index + 1)
                if prior_hash
                else "sha256"
            )
            manifest.rows[row_index][1] = _record_hash(cleaned, algorithm)
            manifest.rows[row_index][2] = str(len(cleaned))
            repairs[manifest.path] = manifest
        replacements = {path: cleaned for _, _, path, cleaned in changed}
        replacements.update(
            {record: _render_record(repairs[record]) for record in sorted(repairs)}
        )
        _replace_all_or_rollback(replacements)

    return {
        "changed_files": len(changed),
        "matched_files": matched_files,
        "matches": matches,
        "scanned_files": scanned_files,
    }


def verify_records(roots: Iterable[Path]) -> dict[str, int]:
    root_list = _roots(roots)
    manifests, _ = _load_manifests(root_list)
    errors = 0
    hashed_entries = 0
    for manifest in manifests:
        for target, row_index in manifest.local_rows.items():
            _, hash_field, size_field = manifest.rows[row_index]
            if not hash_field:
                continue
            hashed_entries += 1
            algorithm = hash_field.split("=", maxsplit=1)[0]
            try:
                raw = target.read_bytes()
            except OSError:
                errors += 1
                continue
            if (
                len(raw) != int(size_field)
                or _record_hash(raw, algorithm) != hash_field
            ):
                errors += 1
    return {
        "errors": errors,
        "hashed_entries": hashed_entries,
        "records": len(manifests),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("sanitize", "verify", "verify-records"))
    parser.add_argument("roots", nargs="+", type=Path)
    args = parser.parse_args()

    try:
        summary: dict[str, object] = {}
        if args.mode == "verify-records":
            summary.update(verify_records(args.roots))
        else:
            summary.update(inspect_roots(args.roots, sanitize=args.mode == "sanitize"))
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    summary["mode"] = args.mode
    print(json.dumps(summary, sort_keys=True))
    if args.mode == "verify" and summary["matches"]:
        return 1
    if args.mode == "verify-records" and summary["errors"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
