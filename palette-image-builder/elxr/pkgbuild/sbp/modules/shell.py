"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Shell-script build system module. Vendored from pasha's
``pasha/modules/simaai/shell.py`` with imports rewritten to ``sbp``.
"""

import os
from sbp import utils
from sbp.modules.base import ModuleBase
from sbp.modules.builder import Task, Builder

class ShellTask(Task):
   def run(self, args):

       for c in args[0]:
         self.cmds.append(self.env.replace_vars(c))

       self.cmds.extend(self.appcmds)
       new_env = os.environ.copy()

       new_env["TOOLCHAIN_PATH" ] = "/usr/bin"

       new_env.update(self.env.env_extra)

       new_env["PATH"] = os.environ.get("PATH") + ":" + new_env["TOOLCHAIN_PATH"]

       for a in args[0]:
         if "install" in a:
           new_env["DESTDIR"] = str(self.env.outdir.joinpath("install"))

       curr_dir = os.getcwd()

       os.chdir(self.env.sourcedir)
       for c in self.cmds:
         if args[1]:
            if os.system(c):
                raise Exception(f"Shell command {c} failed")
         else:
            if utils.run_command(c, env=new_env, shell=True)[0]:
                raise Exception(f"Shell command {c} failed")

       os.chdir(curr_dir)

class Shell(Builder):
    """ Builder for Makefile based projects """
    def __init__(self, stage, state):
        super().__init__(stage, state)

        self.args["build"] = [stage.get("commands", ["pwd"]), stage.get("use_os_system", False)]

        self.args["install"] = [stage.get("install", [""]), False]

        self.tasks = self.tasks + [ShellTask("build", self.env, stage)]
        self.tasks = self.tasks + [ShellTask("install", self.env, stage)]


class ShellPkg(ModuleBase):
    """Module that fetches and compiles package from sources via shell script."""
    def __init__(self, state, config, stage):
        self.state = state
        self.config = config
        self.stage = stage
        self.rootfs = self.state.workspace.joinpath(f"{self.config.name}/rootfs")

    def run(self):
        Shell(self.stage, self.state).run()
