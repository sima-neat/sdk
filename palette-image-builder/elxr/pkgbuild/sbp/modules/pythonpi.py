"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

pypi.org-based Python build system module. Vendored from pasha's
``pasha/modules/simaai/pythonpi.py`` with imports rewritten to ``sbp``.
"""

import os
import glob
import shutil
import sys
from sbp import utils
from sbp.modules.base import ModuleBase
from sbp.modules.builder import Task, Builder


class PythonPiBuild(Task):
   def run(self, args):
        targets = args

        version = args[0].split('-')[0]

        cmd = [ "pip", "install", "--no-deps", "--platform", args[1], "--target", self.env.installdir.joinpath("usr/local/lib/python3.13/dist-packages"), version ]
        self.logging.debug(cmd)
        if utils.run_command(cmd)[0]:
            raise Exception("Python pip install failed")


class PythonPiBuildClean(Task):
   def run(self, args):
        targets = args

        cmd = [ "rm", "-rf", self.env.installdir.joinpath("usr/local/lib/python3.13/dist-packages") ]
        self.logging.debug(cmd)
        if utils.run_command(cmd)[0]:
            raise Exception("Cleaning folder failed")


class PythonPi(Builder):
    """ Builder for Python projects downloaded from pypi.org """
    def __init__(self, stage, state):
        super().__init__(stage, state)

        self.args["deps"] = self.args["deps"] + ["python3", "python3-dev", "python3-pip", "python3-installer"]

        # Parsing build arguments
        self.args["build"] = [stage.get("pippkg", self.env.pkgname.removeprefix("python3-") + "==" +
                                        self.env.debinfo.version), stage.get("platform", "manylinux_2_27_aarch64")]

        # Add Makefile specific tasks
        self.tasks = self.tasks + [PythonPiBuild("build", self.env, stage)]
        self.tasks = self.tasks + [PythonPiBuildClean("buildclean", self.env, stage)]


class PythonPiPkg(ModuleBase):
    """Module that fetches Python package from pypi.org and packs it into a deb file."""
    def __init__(self, state, config, stage):
        self.state = state
        self.config = config
        self.stage = stage
        self.rootfs = self.state.workspace.joinpath(f"{self.config.name}/rootfs")


    def run(self):
        PythonPi(self.stage, self.state).run()
