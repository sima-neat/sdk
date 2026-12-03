#!/usr/bin/env python3
"""Exercise Agate publication with local substitutes for network services."""

import bz2
import gzip
import lzma
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
VERSION = "3.0.0~git202609090513.9e68a68-1218"

# Real validation, index preparation, inventory comparison and reporting run.
# Only downloads, AWS and Linux host utilities are replaced.
MOCK = r'''
import fnmatch, json, os, shutil, sys
from pathlib import Path
root = Path(os.environ["MOCK_ROOT"])
name = Path(sys.argv[0]).name
args = sys.argv[1:]
with (root / "calls").open("a") as log:
    log.write(json.dumps([name, *args]) + "\n")
if name in ("flock", "getent"):
    sys.exit(0)
channel = os.environ.get("DEBIAN_MIRROR_CHANNEL", "daily")
work = root / "work" / (channel if channel != "daily" else "")
if name == "curl":
    assert args[-1] == f"http://sw-web.eng.sima.ai/deb/{channel}/dists/agate/InRelease"
    shutil.copyfile(root / "fixture/dists/agate/InRelease", args[args.index("--output") + 1])
elif name == "apt-mirror2":
    config = Path(args[0]).read_text()
    assert f"deb [ arch=arm64 by-hash=no ] http://sw-web.eng.sima.ai/deb/{channel} agate non-free" in config
    assert f"set mirror_path {work}/agate\n" in config
    shutil.copytree(root / "fixture", work / "agate/repository", dirs_exist_ok=True)
elif name == "aws":
    def local(value):
        if value.startswith("s3://bucket/"):
            return root / "s3" / value.removeprefix("s3://bucket/")
        return Path(value)
    if args[:2] == ["s3", "cp"]:
        src, dst = map(local, args[2:4])
        if not src.exists(): sys.exit(1)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        if "--metadata" in args:
            metadata = dict(x.split("=", 1) for x in args[args.index("--metadata") + 1].split(","))
            dst.with_suffix(".metadata").write_text(json.dumps({"Metadata": metadata}))
    elif args[:2] == ["s3api", "head-object"]:
        path = root / "s3" / args[args.index("--key") + 1]
        if not path.exists(): sys.exit(1)
        metadata = path.with_suffix(".metadata")
        print(metadata.read_text() if metadata.exists() else "{}")
    elif args[:2] == ["s3", "rm"]:
        local(args[2]).unlink(missing_ok=True)
    elif args[:2] == ["s3", "sync"]:
        src, dst = map(local, args[2:4])
        rules = [(args[i], args[i + 1]) for i in range(4, len(args) - 1)
                 if args[i] in ("--exclude", "--include")]
        for path in src.rglob("*"):
            if not path.is_file(): continue
            relative = path.relative_to(src)
            include = True
            for rule, pattern in rules:
                if fnmatch.fnmatch(relative.as_posix(), pattern):
                    include = rule == "--include"
            if include:
                target = dst / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
    elif args[:2] != ["cloudfront", "create-invalidation"]:
        raise AssertionError(args)
'''


class MirrorSyncTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        binaries = self.root / "bin"
        binaries.mkdir()
        for name in ("curl", "apt-mirror2", "aws", "getent", "flock"):
            path = binaries / name
            path.write_text(f"#!{sys.executable}\n" + MOCK)
            path.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{binaries}:{os.environ['PATH']}",
            "MOCK_ROOT": str(self.root),
            "VULCAN_DEBIAN_MIRROR_BUCKET": "bucket",
            "VULCAN_DEBIAN_MIRROR_KMS_KEY_ID": "test-key",
            "VULCAN_DEBIAN_MIRROR_CLOUDFRONT_DISTRIBUTION_ID": "test-distribution",
            "DEBIAN_MIRROR_REPORT_DIR": str(self.root / "report"),
            "GITHUB_STEP_SUMMARY": str(self.root / "summary"),
        }
        package = self.root / "fixture/pool/non-free/p/palette.deb"
        package.parent.mkdir(parents=True)
        package.write_bytes(b"test package")
        record = (
            f"Package: simaai-palette-modalix\nVersion: {VERSION}\n"
            "Architecture: all\nFilename: pool/non-free/p/palette.deb\n"
            f"Size: {package.stat().st_size}\n"
            f"SHA256: {hashlib.sha256(package.read_bytes()).hexdigest()}\n\n"
        ).encode()
        suite = self.root / "fixture/dists/agate"
        index = suite / "non-free/binary-arm64/Packages.gz"
        index.parent.mkdir(parents=True)
        index.write_bytes(gzip.compress(record, mtime=0))
        release = "Codename: agate\nDate: Wed, 09 Sep 2026 06:45:35 UTC\nArchitectures: arm64\nComponents: non-free\nSHA256:\n"
        for filename, data in [("Packages", record), ("Packages.gz", index.read_bytes())]:
            release += f" {hashlib.sha256(data).hexdigest()} {len(data)} non-free/binary-arm64/{filename}\n"
        for name in ("Release", "InRelease"):
            (suite / name).write_text(release)
        # Old publication and cache must never become Agate's baseline or uploads.
        old = self.root / "s3/pre-release/.mirror/publication.json"
        old.parent.mkdir(parents=True)
        old.write_text('{"source":{"inrelease_sha256":"old-bookworm"}}')
        old_cache = self.root / "work/repository/dists/bookworm/Release"
        old_cache.parent.mkdir(parents=True)
        old_cache.write_text("old bookworm metadata")

    def run_sync(self, *extra):
        result = subprocess.run(
            ["bash", str(ROOT / "scripts/sync-debian-pre-release-mirror.sh"),
             "--work-root", str(self.root / "work"), "--minimum-free-gib", "0", *extra],
            env=self.env, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads((self.root / "report/mirror-sync-result.json").read_text())

    def calls(self):
        return [json.loads(line) for line in (self.root / "calls").read_text().splitlines()]

    def test_publishes_separate_daily_suite_and_then_skips_unchanged(self):
        report = self.run_sync("--publish")
        self.assertEqual(report["result"], "Published")
        self.assertEqual(report["source"]["url"], "http://sw-web.eng.sima.ai/deb/daily")
        self.assertEqual(report["source"]["suite"], "agate")
        self.assertEqual(report["platform"]["versions"], [VERSION])
        self.assertFalse(report["changes"]["baseline_available"])
        release = self.root / "s3/daily/dists/agate/Release"
        self.assertIn("Acquire-By-Hash: yes", release.read_text())
        calls = self.calls()
        self.assertFalse(any("pre-release" in arg or "bookworm" in arg for call in calls for arg in call))
        seeds = [c for c in calls if c[:3] == ["aws", "s3", "sync"] and c[4] == "s3://bucket/daily/dists/"]
        self.assertEqual(len(seeds), 2, "First publication must seed ordinary and by-hash indexes")
        self.assertTrue(any(c[4] == "s3://bucket/daily/pool/" for c in calls if c[:3] == ["aws", "s3", "sync"]))
        (self.root / "calls").write_text("")
        self.assertEqual(self.run_sync("--publish")["result"], "No change")
        self.assertFalse(any(c[0] == "apt-mirror2" or c[:3] == ["aws", "s3", "sync"] for c in self.calls()))

    def test_rebuilt_same_version_preserves_legacy_and_digest_paths(self):
        # Seed the legacy URL to model a client with a pre-migration index.
        legacy = self.root / "s3/daily/pool/non-free/p/palette.deb"
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(b"original public package")
        self.run_sync("--publish")
        before = {p.relative_to(self.root / "s3/daily"): p.read_bytes()
                  for p in (self.root / "s3/daily/pool").rglob("*") if p.is_file()}
        old_release = (self.root / "s3/daily/dists/agate/Release").read_bytes()
        old_indexes = {p: p.read_bytes() for p in
                       (self.root / "s3/daily/dists/agate").rglob("*")
                       if p.is_file() and "by-hash" in p.parts}
        package = self.root / "fixture/pool/non-free/p/palette.deb"
        old_digest = hashlib.sha256(package.read_bytes()).hexdigest()
        package.write_bytes(b"test rebuilt")  # Same size, version and upstream path.
        new_digest = hashlib.sha256(package.read_bytes()).hexdigest()
        index = self.root / "fixture/dists/agate/non-free/binary-arm64/Packages.gz"
        data = gzip.decompress(index.read_bytes()).replace(old_digest.encode(), new_digest.encode())
        index.write_bytes(gzip.compress(data, mtime=0))
        release = "Codename: agate\nArchitectures: arm64\nComponents: non-free\nSHA256:\n"
        for filename, content in [("Packages", data), ("Packages.gz", index.read_bytes())]:
            release += f" {hashlib.sha256(content).hexdigest()} {len(content)} non-free/binary-arm64/{filename}\n"
        for name in ("Release", "InRelease"):
            (index.parents[2] / name).write_text(release)
        report = self.run_sync("--publish")
        self.assertEqual(report["changes"]["counts"]["reused_file_content"], 1)
        self.assertEqual(report["changes"]["counts"]["version_changes"], 0)
        published = self.root / "s3/daily"
        for relative, content in before.items():
            self.assertEqual((published / relative).read_bytes(), content)
        for path, content in old_indexes.items():
            self.assertEqual(path.read_bytes(), content)
        new_path = f"pool/sha256/{new_digest}/palette.deb"
        self.assertEqual((published / new_path).read_bytes(), b"test rebuilt")
        new_release = (published / "dists/agate/Release").read_text()
        self.assertNotEqual(old_release, new_release.encode())
        for line in new_release.splitlines():
            if not line.startswith(" "): continue
            digest, size, name = line.split()
            by_hash = published / "dists/agate" / Path(name).parent / "by-hash/SHA256" / digest
            content = by_hash.read_bytes()
            self.assertEqual(len(content), int(size))
            self.assertEqual(hashlib.sha256(content).hexdigest(), digest)
            if name.endswith("Packages.gz"): content = gzip.decompress(content)
            self.assertIn(f"Filename: {new_path}\n".encode(), content)
        # The persistent upstream cache is never rewritten.
        self.assertIn(b"Filename: pool/non-free/p/palette.deb", gzip.decompress((self.root / "work/agate/repository/dists/agate/non-free/binary-arm64/Packages.gz").read_bytes()))

    def test_master_isolated_publication_and_no_change(self):
        self.run_sync("--publish")
        daily = (self.root / "s3/daily/dists/agate/Release").read_bytes()
        self.env["DEBIAN_MIRROR_CHANNEL"] = "pre-release"
        report = self.run_sync("--publish")
        self.assertEqual(report["source"]["url"], "http://sw-web.eng.sima.ai/deb/pre-release")
        self.assertFalse(report["changes"]["baseline_available"])
        self.assertTrue((self.root / "s3/pre-release/dists/agate/Release").is_file())
        self.assertEqual((self.root / "s3/daily/dists/agate/Release").read_bytes(), daily)
        self.assertEqual(self.run_sync("--publish")["result"], "No change")
        self.assertTrue((self.root / "work/pre-release/agate/repository").is_dir())
        self.assertEqual(json.loads((self.root / "s3/pre-release/.mirror/publication.json").read_text())["source"]["inrelease_sha256"], "old-bookworm")

    def test_release_isolated_publication_and_no_change(self):
        self.run_sync("--publish")
        daily = (self.root / "s3/daily/dists/agate/Release").read_bytes()
        self.env["DEBIAN_MIRROR_CHANNEL"] = "release"
        report = self.run_sync("--publish")
        self.assertEqual(report["source"]["url"], "http://sw-web.eng.sima.ai/deb/release")
        self.assertFalse(report["changes"]["baseline_available"])
        self.assertTrue((self.root / "s3/release/dists/agate/Release").is_file())
        self.assertEqual((self.root / "s3/daily/dists/agate/Release").read_bytes(), daily)
        self.assertEqual(self.run_sync("--publish")["result"], "No change")
        self.assertTrue((self.root / "work/release/agate/repository").is_dir())

    def test_compressed_only_indexes_rewrite_every_supported_format(self):
        for suffix, compress, decompress in (
            (".gz", lambda data: gzip.compress(data, mtime=0), gzip.decompress),
            (".xz", lzma.compress, lzma.decompress),
            (".bz2", bz2.compress, bz2.decompress),
        ):
            for advertise_logical in (True, False):
                with self.subTest(suffix=suffix, advertise_logical=advertise_logical):
                    # Fresh publication for each format and Release layout.
                    self.setUp()
                    suite = self.root / "fixture/dists/agate"
                    original = suite / "non-free/binary-arm64/Packages.gz"
                    data = gzip.decompress(original.read_bytes())
                    original.unlink()
                    index = original.with_name("Packages" + suffix)
                    index.write_bytes(compress(data))
                    release = "Codename: agate\nArchitectures: arm64\nComponents: non-free\nSHA256:\n"
                    entries = [(index.name, index.read_bytes())]
                    if advertise_logical:
                        entries.append(("Packages", data))
                    for name, content in entries:
                        release += f" {hashlib.sha256(content).hexdigest()} {len(content)} non-free/binary-arm64/{name}\n"
                    for name in ("Release", "InRelease"):
                        (suite / name).write_text(release)
                    self.run_sync("--publish")
                    public = self.root / "s3/daily"
                    index_name = f"non-free/binary-arm64/Packages{suffix}"
                    release = (public / "dists/agate/Release").read_text()
                    digest, size, _ = next(line.split() for line in release.splitlines()
                                           if line.endswith(" " + index_name))
                    by_hash = public / "dists/agate/non-free/binary-arm64/by-hash/SHA256" / digest
                    content = by_hash.read_bytes()
                    self.assertEqual(hashlib.sha256(content).hexdigest(), digest)
                    self.assertEqual(len(content), int(size))
                    rewritten = decompress(content).decode()
                    filename = next(line.removeprefix("Filename: ") for line in rewritten.splitlines()
                                    if line.startswith("Filename: "))
                    self.assertTrue(filename.startswith("pool/sha256/"))
                    self.assertEqual((public / filename).read_bytes(), b"test package")
                    self.assertFalse((public / "pool/non-free/p/palette.deb").exists())

    def test_corrupt_upstream_package_still_blocks_publication(self):
        (self.root / "fixture/pool/non-free/p/palette.deb").write_bytes(b"bad checksum")
        result = subprocess.run(
            ["bash", str(ROOT / "scripts/sync-debian-pre-release-mirror.sh"),
             "--work-root", str(self.root / "work"), "--minimum-free-gib", "0", "--publish"],
            env=self.env, text=True, capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SHA256 mismatch", result.stderr)
        self.assertFalse(any(c[:3] == ["aws", "s3", "sync"] for c in self.calls()))

    def test_validation_only_does_not_publish(self):
        report = self.run_sync()
        self.assertEqual(report["result"], "Validated only")
        self.assertEqual(report["platform"]["versions"], [VERSION])
        self.assertFalse((self.root / "s3/daily").exists())
        self.assertFalse(any(c[:3] == ["aws", "s3", "sync"] for c in self.calls()))


if __name__ == "__main__":
    unittest.main()
