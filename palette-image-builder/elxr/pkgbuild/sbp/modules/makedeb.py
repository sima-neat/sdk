"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Debian native (dpkg-buildpackage) build system module. Vendored from pasha's
``pasha/modules/simaai/makedeb.py`` with imports rewritten to ``sbp``.
"""

import os
import apt
from datetime import datetime
from sbp import utils
from sbp.modules.base import ModuleBase
from sbp.modules.builder import Task, Builder


class MakeDebDeps(Task):
    """ Almost full copy of PopDeps class from builder.py """
    def get_candidate(self, cache, dep):
        try:
            if "=" in dep:
                checkdep = dep.split("=")[0]
                version = dep.split("=")[1]
                for c in cache[checkdep].versions:
                    if version in c.version:
                        return c
            else:
               return cache[dep].candidate
        except KeyError:
            # "<name>:<arch>" never resolves for an Architecture: all
            # package - apt files those under the native architecture.
            # Retry the bare name and accept the candidate only if it
            # really is arch-independent (and still matches any version
            # pin, with the same substring semantics as above).
            name, _, version = dep.partition("=")
            if ":" in name:
                try:
                    candidate = cache[name.split(":")[0]].candidate
                    if (candidate and candidate.architecture == "all"
                            and (not version or version in candidate.version)):
                        return candidate
                except KeyError:
                    pass
            self.logging.debug(f"Can't find candidate of {dep}")
        return None

    def add_deps(self, cache, deps, graph):
        for dep in deps:
            if dep in graph:
                continue
            pkg_deps = []
            candidate = self.get_candidate(cache, dep)
            if candidate:
                tdeps = candidate.get_dependencies("Depends")
            else:
                tdeps = []
            for tdep in tdeps:
                for basedep in tdep:
                    # A control file may already arch-qualify a dependency
                    # (e.g. simaai-pcie-ep-dev declares 'linux-libc-dev:arm64').
                    # Appending unconditionally built keys like
                    # 'linux-libc-dev:arm64:arm64' that apt cannot resolve;
                    # get_candidate's arch:all fallback then matched the elxr
                    # mirror's 6.12 linux-libc-dev, whose extraction overwrote
                    # the correct 6.18 kernel uapi headers in the sysroot.
                    name = basedep.name
                    if ":" not in name:
                        name = name + ":arm64"
                    pkg_deps = pkg_deps + [name]

            graph[dep] = pkg_deps
            graph = self.add_deps(cache, pkg_deps, graph)
        return graph

    def download(self, cache, dep, force):
        done_file = self.env.dldir.joinpath(dep + ".done")
        candidate = self.get_candidate(cache, dep)
        if not candidate or not candidate.downloadable:
            self.logging.debug(f"Can't download package {dep}")
            return

        # Re-download if forced, never downloaded, or apt has a newer version.
        cached_version = done_file.read_text().strip() if done_file.is_file() else None
        if not force and cached_version == candidate.version:
            # The .done stamp alone can lie: the dl cache is shared between
            # packages and (on CI) lives on a persistent volume that outlives
            # individual builds, so a stale .deb can sit next to a matching
            # stamp. Trust the cache only if the .deb itself really is the
            # candidate version.
            deb_file = self.env.dldir.joinpath(dep + ".deb")
            ret, ver = utils.run_command(["dpkg-deb", "-f", str(deb_file), "Version"])
            if ret == 0 and ver.strip() == candidate.version:
                return
            self.logging.warning(
                f"Cached {deb_file.name} is "
                f"{ver.strip() if ret == 0 else 'missing/unreadable'} but apt "
                f"candidate is {candidate.version}; re-downloading")

        uri = candidate.uri
        cmd = ["wget", uri, "-O", self.env.dldir.joinpath(dep + ".deb")]
        ret, log = utils.run_command(cmd)
        if ret != 0:
            self.logging.error(f"Error while downloading OSS package {dep}:\n{log}")
            return
        touch = True
        for always in self.env.always_dl_urls:
            if always in uri:
                touch = False
                break
        if touch:
            done_file.write_text(candidate.version)

    def run(self, args):
        self.logging.info("Use dependencies from debian/control file")

        # save cur dir and go to source dir
        cur_dir = os.getcwd()
        os.chdir(self.env.sourcedir)

        # Build-Depends from debian/control file
        hostdeps = []
        targetdeps = []

        # Flag tells we are in Build-Depends
        inside_build_deps = False
        # By default collect all as target_deps
        current_list = targetdeps

        with open("debian/control", "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip() and inside_build_deps:
                    break

                if line.startswith("Build-Depends:"):
                    inside_build_deps = True
                    line = line.replace("Build-Depends:", "")
                elif inside_build_deps and line[0].isalpha():
                    break

                if inside_build_deps:
                    clean_line = line.strip()
                    if not clean_line:
                        continue

                    if "# Host" in clean_line:
                        current_list = hostdeps
                        continue
                    elif "# Target" in clean_line:
                        current_list = targetdeps
                        continue

                    if clean_line.startswith("#"):
                        continue

                    # Clean from commas
                    dep = clean_line.rstrip(",")

                    if dep:
                        # Ignore debhelper-compat
                        if "debhelper-compat" in dep:
                            continue
                        # Convert version format and add arch suffix
                        if " (" in dep and dep.endswith(")"):
                            # Split by first open bracket
                            name, ver = dep.split(" (", 1)
                            # Remove '=' and close bracket, then concatenate
                            ver_clean = ver.replace("=", "").replace(")", "").strip()
                            current_list.append(f"{name}={ver_clean}")
                        else:
                            current_list.append(dep)

        hostdeps[:0] = ['gcc-aarch64-linux-gnu', 'g++-aarch64-linux-gnu']
        targetdeps = [dep.replace("=", ":arm64=", 1) if "=" in dep else f"{dep}:arm64" for dep in targetdeps]

        # Installing as host dependencies. cache.commit() takes the dpkg lock
        # and only runs as root; apt-get can be sudo'd, and only if any missing.
        cache = apt.Cache()
        missing = []
        for dep in hostdeps:
            try:
                pkg = cache[dep]
            except KeyError:
                # A virtual package is satisfied by its provider; anything else
                # is a missing host tool. Without the continue, pkg went stale.
                if cache.is_virtual_package(dep):
                    self.logging.debug(f"{dep} is virtual (provided elsewhere); skipping")
                elif dep.split("=", 1)[0] in getattr(self.env, "manifest_debs", set()):
                    # Built by this manifest for the target, so it can only be
                    # a target dep that lost its '# Target deps' marker.
                    raise Exception(
                        f"{dep} is built by this manifest for {self.env.arch} but "
                        f"is listed as a native build dependency of "
                        f"{self.env.pkgname}; move it under '# Target deps' in "
                        f"its debian/control")
                else:
                    self.logging.warning(f"Can't find host dependency {dep} for {self.env.pkgname}")
                continue
            if not pkg.is_installed:
                self.logging.info(f"Installing {dep} for {self.env.pkgname}")
                missing.append(dep)
        if missing:
            # dpkg writes straight to the inherited fds, so capture them into
            # this task's log; DEBIAN_FRONTEND via env(1) as sudo resets it.
            cmd = utils.sudo_cmd(["env", "DEBIAN_FRONTEND=noninteractive",
                                  "apt-get", "install", "-y"] + missing)
            with utils.redirect_fds(self.env.logdir.joinpath(f"{self.name}.log")):
                ret, log = utils.run_command(cmd)
            if ret:
                raise Exception(
                    f"Failed to install host dependencies of {self.env.pkgname} "
                    f"({', '.join(missing)}):\n{log}")
            # Installing invalidates the cache's internal state - without a
            # reopen the target-dep lookups below can miss packages.
            cache.open()

        # Installing as target dependencies
        graph = {}
        graph = self.add_deps(cache, targetdeps, graph)
        manifest_pkgs = getattr(self.env, "manifest_pkgs", set())
        for dep in graph:
            self.download(cache, dep, False)
            deb = self.env.dldir.joinpath(dep + ".deb")
            if not deb.is_file():
                msg = (f"Dependency {dep} of {self.env.pkgname}: "
                       f"no apt candidate and no cached .deb")
                # Fatal only when the dep is exactly a package this manifest
                # builds for the build architecture ("<name>:<arch>"), e.g. a
                # 'rare' package missing from the repo when building only the
                # frequent group. A second qualifier names a variant the
                # manifest does not produce ("foo:arc:arm64" - an arc build
                # appended with the arm64 build arch); such cross-arch deps,
                # virtual packages, arch:all lookups and renamed upstream debs
                # never resolved here and stay tolerated.
                parts = dep.split(":")
                if (len(parts) == 2 and parts[1] == self.env.arch
                        and parts[0] in manifest_pkgs):
                    raise Exception(msg)
                if dep in targetdeps and len(parts) == 2:
                    self.logging.warning(msg)
                else:
                    self.logging.debug(msg)
                continue
            if not self.get_candidate(cache, dep):
                # Name the version so a stale cache entry poisoning the
                # sysroot is visible in deps.log instead of surfacing later
                # as an unrelated compile error.
                ret, ver = utils.run_command(["dpkg-deb", "-f", str(deb), "Version"])
                self.logging.warning(
                    f"{dep} is not in any apt repo, using cached {deb.name} "
                    f"(version {ver.strip() if ret == 0 else 'unreadable'})")
            if utils.run_command(["dpkg-deb", "-x", str(deb), str(self.env.sysrootdir)])[0]:
                raise Exception(f"Failed to extract {deb} into the sysroot")

        # go back prev dir
        os.chdir(cur_dir)

        # Run deps_append commands. Mirrors PopDeps in builder.py: without
        # this, a manifest that drops bdeps to source its build deps from
        # debian/control (which is what selects this task over PopDeps) would
        # silently lose its deps_append hook. Run after the chdir back, so the
        # commands see the same cwd (configs/packages) that PopDeps gives them
        # and their relative paths keep working.
        for cmd in self.appcmds:
            if utils.run_command(cmd)[0]:
                raise Exception("Post deps commands failed")

class MakeDebConfig(Task):
    def run(self, args):
        user = os.environ.get("USER", "anonymous")
        os.environ.setdefault("DEBEMAIL", f"{user}@localhost")  # the caller's wins

        build_type = os.environ.get("BUILD_TYPE", "custom")
        build_number = os.environ.get("BUILD", "0")
        build_time = os.environ.get("BUILDTIME", datetime.now().strftime('%Y%m%d%H%M'))

        curr_dir = os.getcwd()
        os.chdir(self.env.sourcedir)

        #discard any transient changes in changelog
        utils.run_command(["git",  "checkout", "--", "debian/changelog"])

        result = utils.run_command(["git",  "rev-parse", "--short", "HEAD"])
        if result[0]:
            raise Exception("Failed to get package's hash")

        commit = result[1]
        result = utils.run_command(["dpkg-parsechangelog",  "-SVersion"])
        if result[0]:
            raise Exception("Failed to get package's version")

        pkg_version = result[1]

        if build_type == "release":
            version_string = f"{pkg_version}"
        elif build_type == "pre-release":
            version_string = f"{pkg_version}~pre{build_number}"
        else:
            version_string = f"{pkg_version}~git{build_time}.{commit}-{build_number}"

        result = utils.run_command(["dch", "-b", "-v", version_string, "Updated Version String"])
        if result[0]:
            raise Exception("Failed to update package's version")

        os.chdir(curr_dir)

class MakeDebBuild(Task):
    def run(self, args):

        new_env = os.environ.copy()

        new_env["CROSS_COMPILE"] = str(self.env.crosscompile)
        new_env["CC"] = str(self.env.cc)
        new_env["CXX"] = str(self.env.cxx)
        new_env["LD"] = str(self.env.ld)
        new_env["STRIP"] = str(self.env.strip)
        new_env["OBJDUMP"] = str(self.env.objdump)
        new_env["OBJCOPY"] = str(self.env.objcopy)
        new_env["HOSTCC"] = str(self.env.hostcc)
        new_env["HOSTCPP"] = str(self.env.hostcxx)
        new_env["HOSTCXX"] = str(self.env.hostcxx)
        new_env["CFLAGS"] = str(self.env.cflags)
        new_env["CXXFLAGS"] = str(self.env.cxxflags)
        new_env["CPPFLAGS"] = str(self.env.cppflags)
        new_env["LDFLAGS"] = str(self.env.ldflags)
        new_env["MAKEFLAGS"] = str(self.env.makeflags)
        new_env["DEB_HOST_ARCH"] = str(self.env.arch)
        new_env["SYSROOT"] = str(self.env.sysrootdir)
        new_env["CMAKE_SYSROOT"] = str(self.env.sysrootdir)
        new_env["CMAKE_FIND_ROOT_PATH"] = str(self.env.sysrootdir)
        new_env["CMAKE_PREFIX_PATH"] = str(self.env.sysrootdir) + "/usr/lib/aarch64-linux-gnu/"
        new_env["SETUPTOOLS_EXT_SUFFIX"] = ".cpython-313-aarch64-linux-gnu.so"
        new_env["PYBUILD_PYTHON"] = "python3.13"

        deb_opts, dh_opts = self.env.get_deb_build_flags()
        new_env["DEB_BUILD_OPTIONS"] = " ".join(deb_opts)
        if dh_opts:
            new_env["DH_OPTIONS"] = " ".join(dh_opts)
        
        new_env.update(self.env.env_extra)

        # Mirror the shell module: a package that pins a vendor toolchain via
        # TOOLCHAIN_PATH (a vendor cross compiler) expects it on PATH, because
        # its debian/rules may invoke the compiler by bare name rather than by
        # an absolute path.
        toolchain_path = new_env.get("TOOLCHAIN_PATH")
        if toolchain_path:
            new_env["PATH"] = new_env.get("PATH", "") + ":" + toolchain_path

        cmd = ["dpkg-buildpackage -us -uc -b -d"]

        curr_dir = os.getcwd()
        os.chdir(self.env.sourcedir)

        self.logging.debug(cmd)
        if utils.run_command(cmd, env=new_env, shell=True)[0]:
            raise Exception("dpkg-buildpackage command failed")

        os.chdir(curr_dir)

class MakeDeb(Builder):
    """ Builder for Debian Make based projects """
    def __init__(self, stage, config, state):
        super().__init__(stage, state)

        # If yaml recipe does not contain bdeps option section
        # remove default deps task and add custom instead which
        # use build dependencies from internal debian/control file
        if "bdeps" not in config.get("options"):
            for task in self.tasks:
                if task.name == 'deps':
                    self.tasks.remove(task)
            self.tasks = self.tasks + [MakeDebDeps("deps", self.env, stage)]

        # Add other makedeb specific tasks
        self.tasks = self.tasks + [MakeDebConfig("configure", self.env, stage)]
        self.tasks = self.tasks + [MakeDebBuild("build", self.env, stage)]

class MakeDebPkg(ModuleBase):
    """Module that fetches and compiles package from sources."""
    def __init__(self, state, config, stage):
        self.state = state
        self.config = config
        self.stage = stage
        self.rootfs = self.state.workspace.joinpath(f"{self.config.name}/rootfs")

    def run(self):
        MakeDeb(self.stage, self.config, self.state).run()
