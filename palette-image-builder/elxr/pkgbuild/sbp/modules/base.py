"""
Copyright (c) 2024 Wind River Systems, Inc.
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Base class for build modules. Vendored from pasha's ``pasha/modules/base.py``.
"""

from abc import ABC, abstractmethod


class ModuleBase(ABC):
    def __init__(self):
        self.workspace = None
        self.rootfs = None

    @abstractmethod
    def run(self):
        pass
