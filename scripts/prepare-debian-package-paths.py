#!/usr/bin/env python3
"""Stage validated packages at immutable paths and rewrite publication indexes."""

from __future__ import annotations

import argparse
import bz2
import gzip
import importlib.util
import json
import lzma
import os
from pathlib import Path
import re
import shutil


SPEC = importlib.util.spec_from_file_location(
    "by_hash", Path(__file__).with_name("prepare-debian-by-hash.py")
)
assert SPEC and SPEC.loader
BY_HASH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BY_HASH)


def prepare(repository: Path, output: Path, suite: str, inventory: Path) -> None:
    # Verify upstream Release checksums and materialize logical Packages first.
    # All modifications are confined to the disposable publication directory.
    dists = output / "dists"
    shutil.copytree(repository / "dists", dists)
    BY_HASH.prepare_distribution(dists, suite)
    paths = {}
    for package in json.loads(inventory.read_text())["packages"]:
        original = str(package["filename"])
        relative = BY_HASH.safe_relative_path(original)
        if relative.parts[0] != "pool":
            raise ValueError(f"package outside pool: {original}")
        digest = str(package["sha256"]).lower()
        if not BY_HASH.SHA256_RE.fullmatch(digest):
            raise ValueError(f"invalid package digest: {original}")
        target = Path("pool/sha256") / digest / relative.name
        paths[original] = (target.as_posix(), digest)
        destination = output / target
        destination.parent.mkdir(parents=True, exist_ok=True)
        # No writes to the shared inode after linking; upstream cache stays intact.
        try:
            os.link(repository / relative, destination)
        except FileExistsError:
            if BY_HASH.file_digests(destination, {"sha256"})["sha256"] != digest:
                raise ValueError(f"conflicting staged package: {destination}")
        except OSError:
            shutil.copyfile(repository / relative, destination)

    suite_dir = dists / suite
    # A Release may advertise only compressed indexes, without a logical
    # Packages entry. Materialize these too so every published form is rewritten.
    for suffix, opener in ((".gz", gzip.open), (".xz", lzma.open), (".bz2", bz2.open)):
        for compressed in suite_dir.rglob("Packages" + suffix):
            if "by-hash" in compressed.relative_to(suite_dir).parts:
                continue
            index = compressed.with_name("Packages")
            if not index.exists():
                with opener(compressed, "rb") as source, index.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
    for index in suite_dir.rglob("Packages"):
        if "by-hash" in index.relative_to(suite_dir).parts:
            continue
        records = index.read_text(encoding="utf-8").split("\n\n")
        rewritten = []
        for record in records:
            if not record.strip():
                continue
            filename = re.search(r"^Filename: (.+)$", record, re.MULTILINE)
            checksum = re.search(r"^SHA256: (.+)$", record, re.MULTILINE)
            if filename is None or checksum is None:
                raise ValueError(f"missing Filename/SHA256 in {index}")
            target, digest = paths[filename[1]]
            if checksum[1].lower() != digest:
                raise ValueError(f"inventory/index digest mismatch: {filename[1]}")
            rewritten.append(record[:filename.start(1)] + target + record[filename.end(1):])
        data = ("\n\n".join(rewritten) + "\n\n").encode()
        index.write_bytes(data)
        for suffix, compress in (
            (".gz", lambda data: gzip.compress(data, mtime=0)),
            (".xz", lzma.compress),
            (".bz2", bz2.compress),
        ):
            compressed = index.with_name(index.name + suffix)
            if compressed.exists():
                compressed.write_bytes(compress(data))

    # Rebuild all advertised checksums after Filename changes. The existing
    # by-hash preparer then verifies these and stages the new immutable indexes.
    release = suite_dir / "Release"
    lines = []
    algorithm = None
    for line in release.read_text().splitlines():
        if line in BY_HASH.CHECKSUM_HEADERS:
            algorithm = BY_HASH.HASH_ALGORITHMS[line]
        elif algorithm and line.startswith(" "):
            _, _, name = line.split(maxsplit=2)
            path = suite_dir / BY_HASH.safe_relative_path(name)
            digest = BY_HASH.file_digests(path, {algorithm})[algorithm]
            line = f" {digest} {path.stat().st_size} {name}"
        else:
            algorithm = None
        lines.append(line)
    release.write_text("\n".join(lines) + "\n")
    # Earlier by-hash objects are hardlinked to rewritten indexes; discard them.
    for directory in suite_dir.rglob("by-hash"):
        shutil.rmtree(directory)
    BY_HASH.prepare_distribution(dists, suite)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.repository, args.output, args.suite, args.inventory)
