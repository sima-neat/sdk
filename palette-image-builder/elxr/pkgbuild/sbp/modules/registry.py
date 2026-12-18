"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

In-process module registry. Replaces the stevedore ``pasha.modules`` entry-point
dispatch with a simple lazy lookup table, keeping the existing ``simaai.*``
identifiers so package manifests build unchanged. Classes are imported on demand
to avoid a circular import between ``pacman`` and this registry.
"""

import importlib

# module identifier (as used in manifests) -> "module_path:ClassName"
_MODULES = {
    "simaai.pacman": "sbp.modules.pacman:PacMan",
    "simaai.makefile": "sbp.modules.makefile:MakefilePkg",
    "simaai.makedeb": "sbp.modules.makedeb:MakeDebPkg",
    "simaai.shell": "sbp.modules.shell:ShellPkg",
    "simaai.cmake": "sbp.modules.cmake:CMakePkg",
    "simaai.pythonsetup": "sbp.modules.pythonsetup:PythonSetupPkg",
    "simaai.pythonpi": "sbp.modules.pythonpi:PythonPiPkg",
}


def get_module(name):
    """Return the build-module class registered under ``name``.

    :param name: module identifier from a manifest's ``module:`` field
                 (e.g. ``simaai.cmake``).
    :raises RuntimeError: if no module is registered under ``name``.
    """
    target = _MODULES.get(name)
    if target is None:
        raise RuntimeError(
            f"Unknown module '{name}'. Known modules: {', '.join(sorted(_MODULES))}"
        )
    module_path, class_name = target.split(":")
    module = importlib.import_module(module_path)
    return getattr(module, class_name)
