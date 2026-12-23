"""
Copyright (c) 2024-2025 Wind River Systems, Inc.
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Build orchestration. Reconstructs ``rucksack.build.Build`` (Wind River's
rucksack, ``rucksack/build.py``; modified by SiMa.ai): load + validate the
manifest, prepare a fresh per-manifest workspace, then run each stage by
dispatching its ``module`` to the corresponding build module.
"""

import logging
import shutil
import sys

from sbp.config import load_config, validate_config
from sbp.modules.registry import get_module

LOG = logging.getLogger(__name__)


class Build:
    """Drive a manifest build from a populated :class:`sbp.state.State`."""

    def __init__(self, state):
        self.state = state

    def prepare_workspace(self, config):
        """Create a fresh workspace for the manifest, removing any previous one."""
        workspace = self.state.workspace.joinpath(config.name)
        if self.state.dry_run:
            LOG.info(f"Dry run: keeping workspace {workspace} as it is")
            return workspace
        LOG.info(f"Creating temporary workspace: {workspace}")
        if workspace.exists():
            LOG.info("Found previous workspace, removing.")
            shutil.rmtree(workspace)
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace

    def run_stage(self, config, stage):
        """Dispatch a single stage to its build module."""
        LOG.info(f"Running {stage.get('name')}")
        module_cls = get_module(stage.module)
        module = module_cls(self.state, config, stage.get("options"))
        module.run()

    def build(self):
        """Load, validate and execute the manifest."""
        LOG.info("Running sbp.")

        config = load_config(self.state.config)
        validate_config(config)

        self.prepare_workspace(config)

        stages = config.get("stages")
        if not stages:
            LOG.error("Configuration has no stages to run.")
            sys.exit(1)

        # stages is a mapping of stage-group -> list of stages (e.g. "install").
        for group, stage_list in stages.items():
            for stage in stage_list:
                self.run_stage(config, stage)
