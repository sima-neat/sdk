#!/usr/bin/env python3
"""Offline stand-in for sima-neat/.github scripts/resolve_sysroot.py in SDK tests.

It accepts the same CLI and writes a receipt with the same fields, deriving the
version from the manifest instead of reading a package index:

* X.Y.Z_develop_BN            -> daily,       X.Y.Z~git000000000000.0000000-N
* X.Y.Z_master_BN             -> pre-release, X.Y.Z~preN
* X.Y.Z_master_BN + pin X.Y.Z -> release,     the pin

Tests compute their expectations with ``expected()`` so they never hard-code
the build that deps/manifest.json currently selects.
"""
import argparse
import json
from pathlib import Path
import re
import sys


def expected(manifest: dict) -> dict:
    firmware = manifest.get("elxr_version")
    match = re.fullmatch(r"([0-9]+\.[0-9]+\.[0-9]+)_(master|develop)_B([1-9][0-9]*)", firmware or "")
    if not match or manifest.get("platform-version") != match[1]:
        raise ValueError("elxr_version and platform-version disagree or are malformed")
    base, branch, build = match.groups()
    pin = (manifest.get("sdk") or {}).get("sysroot-version")
    if pin is not None:
        if branch != "master" or not isinstance(pin, str) or not re.fullmatch(re.escape(base) + r"(?:[-+][0-9A-Za-z.+-]+)?", pin):
            raise ValueError("sdk.sysroot-version must pin an official release matching master firmware base")
        return {"elxr_version": firmware, "sysroot_version": pin, "channel": "release"}
    if branch == "master":
        return {"elxr_version": firmware, "sysroot_version": f"{base}~pre{build}", "channel": "pre-release"}
    return {"elxr_version": firmware, "sysroot_version": f"{base}~git000000000000.0000000-{build}", "channel": "daily"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--expect", action="store_true", help="print the expected receipt fields instead")
    args = parser.parse_args()
    try:
        result = expected(json.loads(args.manifest.read_text()))
    except ValueError as error:
        print(f"Sysroot resolution failed: {error}", file=sys.stderr)
        return 1
    if args.expect:
        print(result["channel"], result["sysroot_version"], result["elxr_version"])
        return 0
    args.receipt.write_text(json.dumps(dict(result, package="simaai-palette-modalix")) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
