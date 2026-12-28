"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Manifest loading and validation. Reconstructs ``rucksack.config.load_config`` /
``validate_config`` from the observed behavior in the build logs:

  Loading configuration file: <path>
  Validating configuration file: <path>
  version: <resolved version>

Package references inside a manifest (``${package:kernel/linux.yaml,...}`` and
``${include:simaai-palette/version}``) are relative to the *directory that
contains the manifest*, so we change into that directory before loading. The
``package`` / ``concat`` / ``loopdev`` resolvers are registered on import of
``sbp.utils``; the ``include`` resolver is added here.
"""

import logging
import os
import sys

import yaml
from omegaconf import OmegaConf

# Importing utils registers the package/concat/loopdev resolvers.
from sbp import utils  # noqa: F401

LOG = logging.getLogger(__name__)

# Package groups a manifest may define, by how often the packages change.
GROUPS = ("frequent", "rare", "opensource")

# Groups whose .debs may be imported from the daily mirror instead of being
# built locally (see sbp.mirror).
IMPORTABLE_GROUPS = ("rare", "opensource")

# Build pipeline tasks in order (mirrored as Builder.order). On-demand tasks
# such as clean/pull/printtasks are not part of it.
PIPELINE_TASKS = ("fetch", "patch", "deps", "configure", "build", "install",
                  "package")


def _include(filename):
    """Resolve ``${include:<path>}`` to the referenced file's content.

    ``include`` is used two ways in the manifests:

    * scalar files, e.g. ``version: ${include:simaai-palette/version}`` (the
      file holds a single value like ``2.2.0``) -> the raw text is returned
      verbatim (stripped), preserving the exact string;
    * YAML structure files, e.g.
      ``rdeps: ${concat:...,${include:simaai-palette/simaai-palette-modalix.yaml}}``
      (the file holds a YAML list/mapping) -> the parsed structure is returned
      so it can be concatenated/merged.

    Paths are relative to the manifest directory (the working directory after
    :func:`load_config`).
    """
    try:
        with open(filename, "r") as f:
            text = f.read()
        parsed = yaml.safe_load(text)
        if isinstance(parsed, (list, dict)):
            return parsed
        return text.strip()
    except Exception as e:
        LOG.exception(f"Failed to include file {filename}: {e}")
        sys.exit(1)


OmegaConf.register_new_resolver("include", _include, replace=True)


def load_config(config_path):
    """Load a manifest with OmegaConf, resolving relative package references.

    Changes the working directory to the manifest's directory so that nested
    ``${package:...}`` / ``${include:...}`` paths resolve, matching how the
    build is invoked from within the package-config repository.
    """
    config_path = str(config_path)
    LOG.info(f"Loading configuration file: {config_path}")

    config_dir = os.path.dirname(os.path.abspath(config_path))
    config_name = os.path.basename(config_path)

    os.chdir(config_dir)

    try:
        config = OmegaConf.load(config_name)
    except Exception as e:
        LOG.exception(f"Failed to read configuration file {config_path}: {e}")
        sys.exit(1)

    return config


def load_package_groups(options):
    """Map group name -> package-entry list for a pacman stage's options.

    A manifest either points to one package-list file per group::

        groups:
          frequent: packages-frequent.yaml
          rare: packages-rare.yaml
          opensource: packages-opensource.yaml

    or carries a single legacy ``packages:`` list, which is treated as the
    ``frequent`` group. Group-file paths are relative to the manifest
    directory (the working directory after :func:`load_config`); the files
    hold a YAML list of ``${package:...}`` entries. They are loaded with
    OmegaConf directly because the ``include`` resolver does not resolve
    interpolations nested in the included text.
    """
    mapping = options.get("groups")
    if not mapping:
        return {"frequent": options.get("packages") or []}

    groups = {}
    for group, path in mapping.items():
        if group not in GROUPS:
            LOG.error(f"Unknown package group '{group}' in the manifest "
                      f"(supported: {', '.join(GROUPS)})")
            sys.exit(1)
        try:
            groups[group] = OmegaConf.load(path)
        except Exception as e:
            LOG.exception(f"Failed to load package group file {path}: {e}")
            sys.exit(1)
    return groups


def validate_config(config):
    """Light schema validation: ensure required keys exist and log the version."""
    LOG.info("Validating configuration file.")

    if "name" not in config:
        LOG.error("Configuration is missing the required 'name' field.")
        sys.exit(1)
    if "stages" not in config:
        LOG.error("Configuration is missing the required 'stages' field.")
        sys.exit(1)

    version = config.get("version")
    if version is not None:
        LOG.info(f"version: {version}")

    return config
