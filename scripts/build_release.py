#!/usr/bin/env python3
"""Deterministic release bundle generator for Dolphin Programming Language (DPL).

Produces byte-for-byte reproducible artifacts across repeated invocations:
  - release/dpl-v<version>.tar.gz     (gzip mtime=0, sorted paths, normalized uid/gid/mtime)
  - release/dpl-v<version>-manifest.json
  - release/SHA256SUMS.txt

Usage:
  python3 scripts/build_release.py [--output-dir <dir>]
"""

import argparse
import gzip
import hashlib
import io
import json
import os
import sys
import tarfile
from typing import Dict, List, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from dpl import __language_version__, __version__  # noqa: E402

INCLUDED_DIRS = ("dpl", "docs", "examples", "scripts")
INCLUDED_ROOT_FILES = ("README.md", ".env.example", "package.json", "metadata.json")
EXCLUDED_DIR_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache", "node_modules", "dist", "release"}
EXCLUDED_EXTENSIONS = {".pyc", ".pyo", ".DS_Store"}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def collect_release_files(repo_root: str = REPO_ROOT) -> List[Tuple[str, str]]:
    """Return sorted list of (archive_rel_path, abs_path) for release inclusion."""
    files: List[Tuple[str, str]] = []

    for fname in INCLUDED_ROOT_FILES:
        abs_path = os.path.join(repo_root, fname)
        if os.path.isfile(abs_path):
            files.append((fname, abs_path))

    for dname in INCLUDED_DIRS:
        base = os.path.join(repo_root, dname)
        if not os.path.isdir(base):
            continue
        for root, dirs, fnames in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIR_NAMES)
            for fname in sorted(fnames):
                if any(fname.endswith(ext) for ext in EXCLUDED_EXTENSIONS):
                    continue
                abs_path = os.path.join(root, fname)
                rel_path = os.path.relpath(abs_path, repo_root).replace(os.sep, "/")
                files.append((rel_path, abs_path))

    files.sort(key=lambda item: item[0])
    return files


def build_reproducible_release(output_dir: str, repo_root: str = REPO_ROOT) -> Dict[str, object]:
    """Create deterministic .tar.gz, manifest JSON, and SHA256SUMS.txt."""
    os.makedirs(output_dir, exist_ok=True)
    prefix = f"dpl-v{__version__}"
    archive_name = f"{prefix}.tar.gz"
    manifest_name = f"{prefix}-manifest.json"
    sums_name = "SHA256SUMS.txt"

    files = collect_release_files(repo_root)
    file_entries: List[Dict[str, object]] = []

    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for rel_path, abs_path in files:
            with open(abs_path, "rb") as fh:
                data = fh.read()
            digest = _sha256_bytes(data)
            file_entries.append({
                "path": rel_path,
                "bytes": len(data),
                "sha256": digest,
            })
            info = tarfile.TarInfo(name=f"{prefix}/{rel_path}")
            info.size = len(data)
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = "root"
            info.gname = "root"
            info.mode = 0o755 if rel_path.endswith("build_release.py") else 0o644
            tf.addfile(info, io.BytesIO(data))

    gz_buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=gz_buf, mtime=0, compresslevel=9) as gz:
        gz.write(tar_buf.getvalue())
    archive_bytes = gz_buf.getvalue()
    archive_sha256 = _sha256_bytes(archive_bytes)

    archive_path = os.path.join(output_dir, archive_name)
    with open(archive_path, "wb") as fh:
        fh.write(archive_bytes)

    manifest = {
        "name": "dolphin-language",
        "version": __version__,
        "languageVersion": __language_version__,
        "reproducible": True,
        "archive": {
            "filename": archive_name,
            "bytes": len(archive_bytes),
            "sha256": archive_sha256,
        },
        "fileCount": len(file_entries),
        "totalSourceBytes": sum(int(e["bytes"]) for e in file_entries),
        "targets": {
            "astInterpreter": "supported-default",
            "nativeIRVM": "supported-opt-in",
            "selfHostingCompiler": "supported-stage-3",
            "aiStdlib": "supported-optional-server-adapter",
            "databaseStdlib": "supported-sqlite-builtin",
            "webES2022": "supported",
            "androidKotlinCompose": "project-export-only",
            "hardwareBackend": "not-implemented-deferred-phase-8",
        },
        "files": file_entries,
    }
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    manifest_sha256 = _sha256_bytes(manifest_bytes)
    manifest_path = os.path.join(output_dir, manifest_name)
    with open(manifest_path, "wb") as fh:
        fh.write(manifest_bytes)

    sums_text = (
        f"{archive_sha256}  {archive_name}\n"
        f"{manifest_sha256}  {manifest_name}\n"
    )
    sums_path = os.path.join(output_dir, sums_name)
    with open(sums_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(sums_text)

    return {
        "version": __version__,
        "outputDir": output_dir,
        "archivePath": archive_path,
        "archiveBytes": len(archive_bytes),
        "archiveSha256": archive_sha256,
        "manifestPath": manifest_path,
        "manifestSha256": manifest_sha256,
        "sumsPath": sums_path,
        "fileCount": len(file_entries),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build reproducible DPL release archive.")
    parser.add_argument(
        "--output-dir",
        default=os.path.join(REPO_ROOT, "release"),
        help="Destination directory for release artifacts (default: ./release)",
    )
    args = parser.parse_args()
    result = build_reproducible_release(os.path.abspath(args.output_dir))
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
