"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Makefile build system module. Vendored from pasha's
``pasha/modules/simaai/makefile.py`` with imports rewritten to ``sbp``.
"""

import shlex

from sbp import utils
from sbp.modules.base import ModuleBase
from sbp.modules.builder import Task, Builder


class MakefileTask(Task):
   def run(self, args):
        targets = args

        self.env.builddir.mkdir(parents=True, exist_ok=True)
        cmd = ["make"]
        cmd.extend(shlex.split(self.env.makeflags))
        cmd.extend([f"CROSS_COMPILE={self.env.crosscompile}"])
        cmd.extend([f"CC={self.env.cc}"])
        cmd.extend([f"CXX={self.env.cxx}"])
        cmd.extend([f"LD={self.env.ld}"])
        cmd.extend([f"STRIP={self.env.strip}"])
        cmd.extend([f"OBJDUMP={self.env.objdump}"])
        cmd.extend([f"OBJCOPY={self.env.objcopy}"])
        cmd.extend([f"HOSTCC={self.env.hostcc}"])
        cmd.extend([f"HOSTCPP={self.env.hostcc}"])
        cmd.extend([f"HOSTCXX={self.env.hostcxx}"])
        cmd.extend([f"CFLAGS={self.env.cflags}"])
        cmd.extend([f"CXXFLAGS={self.env.cxxflags}"])
        cmd.extend([f"CPPFLAGS={self.env.cflags}"])
        cmd.extend([f"CROSS_COMPILE={self.env.crosscompile}"])
        cmd.extend(["-C", str(self.env.sourcedir)])
        cmd.extend([f"O={self.env.odir}"])
        for a in args:
            if "install" in a:
                cmd.extend([f"DESTDIR={self.env.installdir}"])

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
                raise Exception("make command failed")

class Makefile(Builder):
    """ Builder for Makefile based projects """
    def __init__(self, stage, state):
        super().__init__(stage, state)

        # Parsing configure arguments
        self.args["configure"] = [stage.get("config", "")]

        # Parsing build arguments
        self.args["build"] = stage.get("targets", ["all"])

        # Parsing install arguments
        self.args["install"] = stage.get("install", [""])

        # Buildclean arguments are hardcoded
        self.args["buildclean"] = ["clean"]

        # Add Makefile specific tasks
        self.tasks = self.tasks + [MakefileTask("configure", self.env, stage)]
        self.tasks = self.tasks + [MakefileTask("build", self.env, stage)]
        self.tasks = self.tasks + [MakefileTask("install", self.env, stage)]
        self.tasks = self.tasks + [MakefileTask("buildclean", self.env, stage)]


class MakefilePkg(ModuleBase):
    """Module that fetches and compiles package from sources."""
    def __init__(self, state, config, stage):
        self.state = state
        self.config = config
        self.stage = stage
        self.rootfs = self.state.workspace.joinpath(f"{self.config.name}/rootfs")


    def run(self):
        Makefile(self.stage, self.state).run()
