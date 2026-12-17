#!/usr/bin/env python3
"""Run the offline bundle's "Resolve image and package version" step offline.

The step decides which SDK image an offline package is built from. It must
match where docker-build.yml publishes each kind of ref, or the bundle waits
for an image that never appears (as happened to v3.1.0_weekly_B3120).
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/offline-sdk-bundle.yml"


def resolve_step() -> str:
    """Return the shell script of the resolve step, without YAML indentation."""
    lines = WORKFLOW.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == "- name: Resolve image and package version")
    run = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
    indent = len(lines[run + 1]) - len(lines[run + 1].lstrip())
    body = []
    for line in lines[run + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        body.append(line[indent:])
    return "\n".join(body) + "\n"


def resolve(head_branch: str, *, branch_exists: bool = False) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        fake_git = tmp / "git"
        # ls-remote --exit-code returns 2 when the branch does not exist.
        fake_git.write_text(f"#!/usr/bin/env bash\nexit {0 if branch_exists else 2}\n")
        fake_git.chmod(0o755)
        output = tmp / "output"
        env = dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}", GITHUB_OUTPUT=str(output),
                   GITHUB_SHA="0" * 40, GITHUB_REPOSITORY="sima-neat/sdk", GITHUB_REPOSITORY_OWNER="sima-neat",
                   GITHUB_TOKEN="", EVENT_NAME="workflow_run", REF="refs/heads/main", REF_NAME="main",
                   INPUT_IMAGE_REF="", INPUT_PACKAGE_VERSION="", INPUT_PACKAGE_RELEASE="",
                   WORKFLOW_RUN_CONCLUSION="success", WORKFLOW_RUN_EVENT="push",
                   WORKFLOW_RUN_HEAD_BRANCH=head_branch, WORKFLOW_RUN_HEAD_SHA="a" * 40)
        subprocess.run(["bash", "-c", resolve_step()], env=env, check=True, capture_output=True, text=True)
        return dict(line.split("=", 1) for line in output.read_text().splitlines())


class OfflineBundleInputs(unittest.TestCase):
    def check(self, head_branch, image_ref, package_version, **kwargs):
        result = resolve(head_branch, **kwargs)
        self.assertEqual(result["image_ref"], image_ref)
        self.assertEqual(result["package_version"], package_version)
        self.assertEqual(result["should_publish"], "true")
        self.assertEqual(result["require_current_sha_manifest"], "true")

    def test_weekly_snapshot_tag_uses_the_tagged_sdk_image(self):
        self.check("v3.1.0_weekly_B3120", "ghcr.io/sima-neat/sdk:v3.1.0_weekly_B3120", "3.1.0_weekly_B3120")

    def test_release_tags_use_the_tagged_sdk_image(self):
        self.check("v3.0.0", "ghcr.io/sima-neat/sdk:v3.0.0", "3.0.0")
        self.check("v3.0.0.2", "ghcr.io/sima-neat/sdk:v3.0.0.2", "3.0.0.2")

    def test_main_and_branches_use_their_latest_images(self):
        self.check("main", "ghcr.io/sima-neat/sdk:latest", "main")
        self.check("3.1.0-prep", "ghcr.io/sima-neat/sdk-3.1.0-prep:latest", "3.1.0-prep")

    def test_a_branch_named_like_a_tag_stays_a_branch(self):
        self.check("v3.1.0_weekly_B3120", "ghcr.io/sima-neat/sdk-v3.1.0_weekly_b3120:latest",
                   "v3.1.0_weekly_B3120", branch_exists=True)

    def test_malformed_weekly_tags_are_not_release_tags(self):
        for ref in ("v3.1.0_weekly_B0", "v3.1.0_weekly_3120", "v3.1.0_weekly_B3120x"):
            with self.subTest(ref=ref):
                self.assertTrue(resolve(ref)["image_ref"].endswith(":latest"))


if __name__ == "__main__":
    unittest.main()
