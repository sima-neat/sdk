#!/usr/bin/env python3
"""Verify setup's installed extensions as the configured editor user.

This only inspects installation; it never repairs a missing extension.
"""
import json
import os
from pathlib import Path
import subprocess
import sys


def requires_agent_extensions(manifest):
    return manifest.get("platform-only") is not True


def validate(expected, listing):
    installed = {}
    for line in listing.splitlines():
        extension_id, separator, version = line.strip().rpartition("@")
        if separator:
            installed[extension_id.lower()] = version
    for extension_id in (() if expected is None else ("openai.chatgpt", "anthropic.claude-code")):
        version = expected["extensions"][extension_id]
        if installed.get(extension_id) != version:
            raise ValueError(
                f"{extension_id}: expected {version}, installed "
                f"{installed.get(extension_id, 'missing')}"
            )
    if "sima-neat.sima-neat" not in installed:
        raise ValueError("SiMa Neat extension is missing")
    return installed


def main():
    manifest_path = os.environ.get("SDK_DEPS_MANIFEST", "/usr/local/share/sima-sdk/deps/manifest.json")
    manifest = json.loads(Path(manifest_path).read_text())
    expected = None
    if requires_agent_extensions(manifest):
        expected = json.loads(subprocess.check_output(
            ["sdk-components", "resolve", "--json"], text=True
        ))
        if expected.get("available") is not True:
            raise ValueError("SDK qualified component versions are unavailable")
    else:
        print("Platform-only snapshot: optional Codex/Claude VS Code extensions are not qualified or checked.")
    listing = subprocess.check_output([
        "/opt/code-server/bin/code-server", "--config", "/dev/null",
        "--extensions-dir", sys.argv[1], "--list-extensions", "--show-versions",
    ], text=True)
    installed = validate(expected, listing)
    checked = ("sima-neat.sima-neat",) if expected is None else (
        "sima-neat.sima-neat", "openai.chatgpt", "anthropic.claude-code")
    for extension_id in checked:
        print(f"Verified setup extension: {extension_id}@{installed[extension_id]}")


if __name__ == "__main__":
    main()
