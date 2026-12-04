"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

sbp - SiMa.ai Build Package.

A standalone, self-contained Debian package builder. It is the separated
successor of the ``package`` command that previously lived as a patch on top
of the ``rucksack`` CLI; the orchestration layer (state/config/build) has been
reconstructed here and the build modules vendored from pasha's ``simaai``
modules so that ``sbp`` has no runtime dependency on rucksack or pasha.
"""

__version__ = "1.0.0"
