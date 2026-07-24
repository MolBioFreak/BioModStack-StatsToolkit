from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def _joined(*parts: str) -> str:
    return "".join(parts)


BLOCKED_PACKAGES = {
    _joined("async", "pg"),
    _joined("moc", "ca2"),
    _joined("plot", "ly"),
    _joined("psy", "copg"),
    _joined("qs", "lib"),
    _joined("sql", "alchemy"),
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_spdx(path: Path) -> dict[str, object]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("spdxVersion") != "SPDX-2.3":
        raise SystemExit(f"unexpected SPDX version in {path}")
    packages = payload.get("packages")
    if not isinstance(packages, list) or not packages:
        raise SystemExit(f"no package inventory in {path}")
    blocked = sorted(
        {
            str(package.get("name", "")).casefold()
            for package in packages
            if isinstance(package, dict)
            and str(package.get("name", "")).casefold() in BLOCKED_PACKAGES
        }
    )
    if blocked:
        raise SystemExit(f"blocked package inventory in {path}: {blocked}")
    return payload


def _binding(sbom: Path, image_id: str, payload: dict[str, object]) -> dict[str, str]:
    if not image_id.startswith("sha256:") or len(image_id) != 71:
        raise SystemExit("image ID must be a full sha256 digest")
    return {
        "image_id": image_id,
        "sbom_sha256": _sha256(sbom),
        "spdx_name": str(payload.get("name", "")),
        "spdx_version": str(payload.get("spdxVersion", "")),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sbom", type=Path, required=True)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--binding", type=Path, required=True)
    parser.add_argument("--mode", choices=("write", "verify"), required=True)
    args = parser.parse_args()

    payload = _load_spdx(args.sbom)
    expected = _binding(args.sbom, args.image_id, payload)
    if args.mode == "write":
        args.binding.parent.mkdir(parents=True, exist_ok=True)
        args.binding.write_text(
            json.dumps(expected, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    else:
        actual = json.loads(args.binding.read_text(encoding="utf-8"))
        if actual != expected:
            raise SystemExit(
                f"SBOM binding mismatch: expected {expected}, got {actual}"
            )
    print(json.dumps(expected, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
