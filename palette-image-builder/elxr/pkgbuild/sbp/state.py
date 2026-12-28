"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Build state shared between the CLI and the build modules. Reconstructs the
``rucksack.cmd.State`` object the simaai modules consume: ``config``,
``packages``, ``tasks``, ``localdebs`` and ``workspace``.
"""

import os
import pathlib

from sbp.config import GROUPS


# Root of the build workspace. Kept at /var/tmp/rucksack for drop-in
# compatibility with existing package manifests and the container's
# /workspace symlink; override with SBP_WORKSPACE.
DEFAULT_WORKSPACE = "/var/tmp/rucksack"


class State:
    """Context handle carrying the CLI parameters into the build backend."""

    def __init__(self):
        # Path to the manifest file (set by the --config callback).
        self.config = None

        # List of (name, include_dependents) tuples from --packages.
        self.packages = []

        # List of (name, force_following) tuples from --tasks.
        self.tasks = []

        # Package groups selected with --group (comma-separated); defaults
        # to every group.
        self.groups = set(GROUPS)

        # Names of all packages defined in the manifest, regardless of the
        # group selection (set by PacMan). Used by the deps task to tell a
        # missing manifest-built dependency (fatal) from a missing external
        # Debian dependency (tolerated, e.g. virtual packages).
        self.manifest_packages = set()

        # Whether to keep local copies of generated .deb files.
        self.localdebs = False

        # Whether to route compilers through ccache; on by default, turned
        # off with --no-ccache / SBP_CCACHE=0.
        self.ccache = True

        # Force re-import from the mirror even when already present (sbp import).
        self.force = False

        # Verbose logging flag.
        self.debug = False

        # Report what would be built and stop, without cleaning package
        # folders, importing from the mirror or running any build task.
        self.dry_run = False

        # Root workspace directory.
        self.workspace = pathlib.Path(
            os.environ.get("SBP_WORKSPACE", DEFAULT_WORKSPACE)
        )
