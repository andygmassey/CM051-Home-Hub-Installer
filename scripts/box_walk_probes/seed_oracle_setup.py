#!/usr/bin/env python3
"""Verify and stage the pinned synthetic OS003 seed oracle for every walk."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
BUNDLE = HERE / "fixtures" / "seed_oracle"
DEFAULT_MANIFEST = BUNDLE / "manifest.json"
DEFAULT_SOURCE = BUNDLE / "payload"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")


class SetupError(Exception):
    pass


def load_manifest(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SetupError(f"manifest unreadable: {type(exc).__name__}") from exc
    required = {"provenance", "byte_identical_to_source", "source_repository", "source_commit", "source_path", "files"}
    if not isinstance(doc, dict) or set(doc) != required:
        raise SetupError("manifest shape is not the generated provenance plus files map")
    if doc["provenance"] != "schema and generator derived from OS003; bytes synthetic and scanner-clean; pinned by SHA-256 in CM051" or doc["byte_identical_to_source"] is not False:
        raise SetupError("manifest does not state the regenerated, non-byte-identical provenance")
    if doc["source_repository"] != "andygmassey/OS003-Ostler-Release" or not COMMIT.fullmatch(doc["source_commit"]):
        raise SetupError("manifest source repository or commit is invalid")
    if doc["source_path"] != "gates/seed" or not isinstance(doc["files"], dict) or not doc["files"]:
        raise SetupError("manifest source path or files map is invalid")
    for name, digest in doc["files"].items():
        p = PurePosixPath(name)
        if not name or p.is_absolute() or ".." in p.parts or "." in p.parts or "\\" in name:
            raise SetupError(f"unsafe manifest path: {name!r}")
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise SetupError(f"invalid SHA-256 for {name}")
    return doc


def tree_files(root: Path) -> dict[str, Path]:
    if root.is_symlink() or not root.is_dir():
        raise SetupError(f"source is not a real directory: {root}")
    files = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise SetupError(f"symbolic links are refused: {path.relative_to(root)}")
        rel = path.relative_to(root).as_posix()
        if path.is_dir():
            continue
        if not path.is_file():
            raise SetupError(f"non-regular entry is refused: {rel}")
        files[rel] = path
    return files


def verify(root: Path, manifest_path: Path = DEFAULT_MANIFEST, label: str = "source") -> int:
    doc = load_manifest(manifest_path)
    actual = tree_files(root)
    expected = doc["files"]
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing or extra:
        raise SetupError(f"{label} file set differs; missing={missing} extra={extra}")
    bad = []
    for name, path in actual.items():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != expected[name]:
            bad.append(name)
    if bad:
        raise SetupError(f"{label} SHA-256 mismatch: {bad}")
    return len(actual)


def remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def stage(source: Path, destination: Path, scratch: Path, manifest_path: Path = DEFAULT_MANIFEST) -> Path:
    count = verify(source, manifest_path, "pinned source")
    scratch = Path(os.path.abspath(os.path.expanduser(str(scratch))))
    destination = Path(os.path.abspath(os.path.expanduser(str(destination))))
    if destination.parent != scratch or destination == scratch:
        raise SetupError("destination must be a direct child of the scratch root")
    if scratch.is_symlink() or destination.is_symlink():
        raise SetupError("scratch and destination symbolic links are refused")
    scratch.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".seed-oracle-", dir=scratch))
    staged = work / "payload"
    backup = scratch / f".seed-oracle-previous-{uuid.uuid4().hex}"
    moved_old = False
    published = False
    try:
        shutil.copytree(source, staged)
        verify(staged, manifest_path, "staged copy")
        if destination.exists():
            os.replace(destination, backup)
            moved_old = True
        os.replace(staged, destination)
        verify(destination, manifest_path, "published copy")
        published = True
        print(destination)
        print(f"SEED ORACLE SETUP: verified {count} files at {destination}", file=sys.stderr)
        return destination
    except Exception:
        if moved_old and backup.exists():
            if destination.exists() or destination.is_symlink():
                remove_path(destination)
            os.replace(backup, destination)
        raise
    finally:
        if work.exists():
            shutil.rmtree(work)
        if published and backup.exists():
            remove_path(backup)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("verify", "stage"))
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--scratch-root", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "verify":
            count = verify(args.source, args.manifest)
            print(args.source)
            print(f"SEED ORACLE VERIFY: {count} files match the pinned manifest", file=sys.stderr)
        else:
            if args.destination is None or args.scratch_root is None:
                raise SetupError("stage requires --destination and --scratch-root")
            stage(args.source, args.destination, args.scratch_root, args.manifest)
        return 0
    except SetupError as exc:
        print(f"SEED ORACLE SETUP CANNOT-RUN: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"SEED ORACLE SETUP CANNOT-RUN: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
