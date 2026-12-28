"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

setup.py-based Python build system module. Vendored from pasha's
``pasha/modules/simaai/pythonsetup.py`` with imports rewritten to ``sbp``.
"""

import os
import glob
import shutil
import re
import sys
from sbp import utils
from sbp.modules.base import ModuleBase
from sbp.modules.builder import Task, Builder


class PythonSetupBuild(Task):
   def run(self, args):
        targets = args

        self.env.builddir.mkdir(parents=True, exist_ok=True)
        new_env = os.environ.copy()
        new_env["CC"] = self.env.cc
        new_env["CFLAGS"] = f"{self.env.cflags} {self.env.archflags}"
        new_env["CXX"] = self.env.cxx
        new_env["CXXFLAGS"] = f"{self.env.cxxflags} {self.env.archflags}"
        new_env["STAGING_INCDIR"] = str(self.env.sysrootdir.joinpath("usr/include"))
        new_env["STAGING_LIBDIR"] = str(self.env.sysrootdir.joinpath("usr/lib"))
        new_env["NO_FETCH_BUILD"] = "1"
        new_env["SETUPTOOLS_EXT_SUFFIX"] = ".cpython-313-aarch64-linux-gnu.so"
        new_env.update(self.env.env_extra)
        flags = [ "--verbose" ]
        cmd = [ "python3" ]
        for t in targets:
            if t == "":
                continue
            self.logging.debug(f"Target is {t}")
            cmd_with_target = cmd + t.split() + flags
            self.cmds.append(cmd_with_target)
        self.cmds.extend(self.appcmds)
        curr_dir = os.getcwd()
        os.chdir(self.env.sourcedir)
        for c in self.cmds:
            self.logging.debug(c)
            if utils.run_command(c, env=new_env)[0]:
                raise Exception("Python build failed")
        os.chdir(curr_dir)


class PythonSetupInstall(Task):
   def run(self, args):
        targets = args
        installdir = self.env.outdir.joinpath("install")

        if os.path.exists(installdir) and os.path.isdir(installdir):
            shutil.rmtree(installdir)
        self.env.builddir.mkdir(parents=True, exist_ok=True)
        cmd = [ "python3", "-m", "installer", "--compile-bytecode=0", "--destdir=" + str(installdir) ]
        if len(targets) == 0:
            for f in glob.glob(str(self.env.builddir) + "/*.whl"):
                targets = targets + [f]
        for t in targets:
            if t == "":
                continue
            self.logging.debug(f"Target is {t}")
            cmd_with_target = cmd + [t]
            self.cmds.append(cmd_with_target)
        self.cmds.extend(self.appcmds)
        for c in self.cmds:
            self.logging.debug(c)
            if utils.run_command(c)[0]:
                raise Exception("Python install failed")


class PythonSetup(Builder):
    """ Builder for Python projects based on setup.py """
    def __init__(self, stage, state):
        super().__init__(stage, state)

        self.args["deps"] = self.args["deps"] + ["python3", "python3-dev", "python3-pip", "python3-installer"]
        self.args["deps"] = self.args["deps"] + [f"libpython{sys.version_info.major}.{sys.version_info.minor}-dev:arm64"]

        # Parsing build arguments
        self.args["build"] = stage.get("targets", [f"setup.py bdist_wheel --dist-dir {str(self.env.builddir)}"])

        # Install arguments hardcoded for now - all wheel files genrated in build stage
        self.args["install"] = []

        # Buildclean arguments hardcoded for now
        self.args["buildclean"] = ["setup.py clean --all"]

        # Add Makefile specific tasks
        self.tasks = self.tasks + [PythonSetupBuild("build", self.env, stage)]
        self.tasks = self.tasks + [PythonSetupInstall("install", self.env, stage)]
        self.tasks = self.tasks + [PythonSetupBuild("buildclean", self.env, stage)]


class PythonSetupPkg(ModuleBase):
    """Module that fetches and compiles package from sources."""
    def __init__(self, state, config, stage):
        self.state = state
        self.config = config
        self.stage = stage
        self.rootfs = self.state.workspace.joinpath(f"{self.config.name}/rootfs")


    def run(self):
        PythonSetup(self.stage, self.state).run()
