"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

CMake build system module. Vendored from pasha's
``pasha/modules/simaai/cmake.py`` with imports rewritten to ``sbp``.
"""

import glob
import os
from sbp import utils
from sbp.modules.base import ModuleBase
from sbp.modules.builder import Task, Builder

class CMakeConfig(Task):
    def tweak_conf(self, files, old, new):
        for f in glob.glob(files):
            with open(f, "rt") as rf:
                data = rf.read()
                data = data.replace(old, new)
            with open(f, "wt") as wf:
                wf.write(data)

    def run(self, args):
        cmake_params = ["-B",  str(self.env.builddir),
                        "-G", "Ninja", "-DCMAKE_MAKE_PROGRAM=ninja",
                        str(self.env.sourcedir),
                        "-DCMAKE_INSTALL_PREFIX:PATH=/usr",
                        "-DCMAKE_INSTALL_BINDIR:PATH=bin",
                        "-DCMAKE_INSTALL_SBINDIR:PATH=sbin",
                        "-DCMAKE_INSTALL_LIBEXECDIR:PATH=libexec",
                        "-DCMAKE_INSTALL_SYSCONFDIR:PATH=/etc",
                        "-DCMAKE_INSTALL_SHAREDSTATEDIR:PATH=../com",
                        "-DCMAKE_INSTALL_LOCALSTATEDIR:PATH=/var",
                        "-DCMAKE_INSTALL_LIBDIR:PATH=lib/aarch64-linux-gnu",
                        "-DCMAKE_INSTALL_INCLUDEDIR:PATH=include",
                        "-DCMAKE_INSTALL_DATAROOTDIR:PATH=share",
                        "-DPYTHON_EXECUTABLE:PATH=/usr/bin/python3",
                        "-DPython_EXECUTABLE:PATH=/usr/bin/python3",
                        "-DPython3_EXECUTABLE:PATH=/usr/bin/python3",
                        "-DLIB_SUFFIX=",
                        "-DCMAKE_INSTALL_SO_NO_EXE=0",
                        "-DCMAKE_NO_SYSTEM_FROM_IMPORTED=1",
                        "-DCMAKE_EXPORT_NO_PACKAGE_REGISTRY=ON",
                        "-DFETCHCONTENT_FULLY_DISCONNECTED=ON",
                        "-Wno-dev"]
        pcpath = "usr/lib/aarch64-linux-gnu/pkgconfig"
        cmakeconfpath = "usr/lib/aarch64-linux-gnu/cmake"
        self.tweak_conf(str(self.env.sysrootdir.joinpath(pcpath)) + "/*.pc",
                        "=/usr", "=" + str(self.env.sysrootdir.joinpath("usr")))
        self.tweak_conf(str(self.env.sysrootdir.joinpath(cmakeconfpath)) + "/*/*.cmake",
                        "\"usr", "\"" + str(self.env.sysrootdir.joinpath("usr")))
        cmd = ["cmake"] + cmake_params + args
        new_env = os.environ.copy()
        new_env["CC"] = self.env.cc
        new_env["CFLAGS"] = f"{self.env.cflags}"
        new_env["CXX"] = self.env.cxx
        new_env["CXXFLAGS"] = self.env.cxxflags
        new_env["LDFLAGS"] = self.env.ldflags
        new_env["PKG_CONFIG_PATH"] = str(self.env.sysrootdir.joinpath(pcpath))
        new_env.update(self.env.env_extra)
        if utils.run_command(cmd, env=new_env)[0]:
            raise Exception("CMake configure failed")


class CMakeBuild(Task):
    def run(self, args):
        cmd = ["cmake", "--build", str(self.env.builddir), "--target"] + args
        new_env = os.environ.copy()
        new_env["CC"] = self.env.cc
        new_env["CFLAGS"] = self.env.cflags
        new_env["CXX"] = self.env.cxx
        new_env["CXXFLAGS"] = self.env.cxxflags
        new_env["LDFLAGS"] = self.env.ldflags
        for a in args:
            if "install" in a:
                new_env["DESTDIR"] = str(self.env.outdir.joinpath("install"))
        if utils.run_command(cmd, env=new_env)[0]:
            raise Exception("CMake build failed")

class CMake(Builder):
    """ Builder for CMake based projects """
    def __init__(self, stage, state):
        super().__init__(stage, state)

        self.args["deps"] = self.args["deps"] + ["cmake", "ninja-build"]

        # Parsing configure arguments
        cmake_args = ["-DCMAKE_LIBRARY_PATH=$T/usr/lib;$T/usr/lib/aarch64-linux-gnu"] + stage.get("cmake_extra", " ").split()
        self.args["configure"] = [self.env.replace_vars(e) for e in cmake_args]

        # Parsing build arguments
        self.args["build"] = stage.get("targets", ["all"])

        # Parsing install arguments
        self.args["install"] = stage.get("install", ["install"])

        # Buildclean arguments are hardcoded
        self.args["buildclean"] = stage.get("buildclean", ["clean"])

        # Add Makefile specific tasks
        self.tasks = self.tasks + [CMakeConfig("configure", self.env, stage)]
        self.tasks = self.tasks + [CMakeBuild("build", self.env, stage)]
        self.tasks = self.tasks + [CMakeBuild("install", self.env, stage)]
        self.tasks = self.tasks + [CMakeBuild("buildclean", self.env, stage)]


class CMakePkg(ModuleBase):
    """Module that fetches and compiles package from sources."""
    def __init__(self, state, config, stage):
        self.state = state
        self.config = config
        self.stage = stage
        self.rootfs = self.state.workspace.joinpath(f"{self.config.name}/rootfs")


    def run(self):
        CMake(self.stage, self.state).run()
