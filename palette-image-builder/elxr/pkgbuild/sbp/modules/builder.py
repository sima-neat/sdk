"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Build task pipeline and Debian package generation. It started as pasha's
SiMa.ai module ``pasha/modules/simaai/builder.py``.
"""

from datetime import datetime
from pathlib import Path
from string import Template
import logging
import os
import glob
import shutil
import apt
import subprocess
import platform
import time
import re
from sbp import utils
from sbp.config import PIPELINE_TASKS
from sbp.log import die
from sbp.progress import progress

# Only one process can hold the reprepro repo lock at a time, so concurrent CI
# jobs publishing to the same mirror fail immediately when another job is
# already modifying it. Instead of giving up, retry the publish command while
# the mirror is locked for up to MIRROR_LOCK_TIMEOUT seconds.
MIRROR_LOCK_TIMEOUT = 600
MIRROR_LOCK_RETRY_INTERVAL = 10


def is_mirror_locked(log: str) -> bool:
    """Detect reprepro's "database is locked by another instance" error."""
    return "lock file" in log.lower()


def run_repo_command(cmd: list[str]) -> int:
    """Run a mirror-modifying reprepro command, retrying while the repo is
    locked by another process for up to MIRROR_LOCK_TIMEOUT seconds.

    Returns the command's return code. Errors other than a lock conflict
    (e.g. a package version that already exists) are returned immediately.
    """
    deadline = time.monotonic() + MIRROR_LOCK_TIMEOUT
    while True:
        ret, log = utils.run_command(cmd)
        if ret == 0 or not is_mirror_locked(log) or time.monotonic() >= deadline:
            return ret
        logging.warning(
            f"Mirror is locked by another process, retrying in "
            f"{MIRROR_LOCK_RETRY_INTERVAL}s"
        )
        time.sleep(MIRROR_LOCK_RETRY_INTERVAL)

def is_git_repo(log=logging):
    if utils.run_command(['git', 'symbolic-ref', '--short', 'HEAD'])[0]:
        log.warning("No branch checked out (not a git repo or detached HEAD), "
                    "skipping git checks.")
        return False
    return True

class GitStateUnknown(Exception):
    """The git state of a checkout could not be determined.

    Raised instead of answering "in sync": a checkout whose state cannot be
    resolved (failed fetch, no tracking branch) is not the same as an
    up-to-date one, and silently treating it as one drops the package from a
    rebuild with nothing in the log or the exit status to show it. Callers
    decide what an unknown state means for them; the rebuild modes fail
    closed and rebuild the package.
    """

def is_branch_out_of_sync():
    if utils.run_command(['git', 'fetch'])[0]:
        raise GitStateUnknown("failed to fetch remote")
    local = utils.run_command(['git', 'rev-parse', '@'])
    remote = utils.run_command(['git', 'rev-parse', '@{u}'])
    if local[0] or remote[0]:
        raise GitStateUnknown("failed to resolve local or upstream revision "
                              "(no tracking branch?)")
    return local[1] != remote[1]

def is_same_branch(branch):
    current_branch = utils.run_command(['git', 'rev-parse', '--abbrev-ref', 'HEAD'])
    if current_branch[0]:
        raise GitStateUnknown("failed to resolve the checked-out branch")
    return current_branch[1] == branch

def _check_source(sourcedir, predicate, log):
    """Run a git-state predicate inside `sourcedir`. Missing or non-git
    sources are treated as fine (nothing to rebuild); a checkout whose state
    cannot be determined raises :class:`GitStateUnknown` for the caller to
    handle."""
    if not sourcedir.exists():
        return False
    curr_dir = os.getcwd()
    os.chdir(sourcedir)
    try:
        return is_git_repo(log) and predicate()
    finally:
        os.chdir(curr_dir)

def is_source_deviated(sourcedir, branch, log=logging):
    """Wrong branch or out of sync with upstream. Uncommitted changes are
    deliberately NOT checked: the build pipeline itself dirties checkouts
    (dch version bumps in makedeb packages, git-apply'd patches), so local
    dirt cannot be told apart from user edits."""
    return _check_source(sourcedir, lambda: not is_same_branch(branch)
                         or is_branch_out_of_sync(), log)

def is_source_outdated(sourcedir, branch, log=logging):
    """On the right branch but out of sync with upstream."""
    return _check_source(sourcedir, lambda: is_same_branch(branch)
                         and is_branch_out_of_sync(), log)

# Graph-level rebuild modes consumed from --tasks by PacMan (never dispatched
# to a Builder task): predicate to flag a package, plus the label used in the
# rebuild summary log.
REBUILD_MODES = {
    "rebuilddeviated": (is_source_deviated, "deviated"),
    "rebuildupdated": (is_source_outdated, "outdated"),
}

def plan_order(forcetasks, donedir):
    """Tasks a Builder would run for `forcetasks`, plus the done-markers it
    would drop to make them re-run.

    Pure: the markers in `donedir` are only read, never removed, so a dry run
    can report the plan of a package without disturbing it. `donedir` is None
    for a package whose folder a rebuild wipes first - nothing has completed
    there. With no forced task the plan is the pipeline tasks that have not
    completed yet, which is what :meth:`Builder.run` executes.

    :return: (ordered task names, names whose .done marker would be dropped)
    """
    dropped = set()

    def is_done(task):
        return (donedir is not None and task not in dropped
                and donedir.joinpath(task + ".done").exists())

    if not forcetasks:
        return [t for t in PIPELINE_TASKS if not is_done(t)], dropped

    order = []
    pipeline = set()
    # Forced tasks run exactly as requested:
    #   a pipeline task runs just itself
    #   a task after clean extends with all previous to it by order
    #   '+' extends tasks with all subsequent pipeline tasks
    #   '+' in an on-demand task (clean, pull, ...) runs the whole pipeline.
    # On-demand tasks go first, in the order they were given.
    for name, plus in forcetasks:
        if name == "clean":
            dropped.update(PIPELINE_TASKS)
        if name in PIPELINE_TASKS:
            index = PIPELINE_TASKS.index(name)
            # do only undone tasks presiding before current (all presiding if clean was))
            for prev in PIPELINE_TASKS[:index]:
                if not is_done(prev):
                    order = order + [prev]
            # do all tasks after current one
            pipeline.update(PIPELINE_TASKS[index:] if plus else [name])
        else:
            if name not in order:
                order = order + [name]
            if plus:
                pipeline.update(PIPELINE_TASKS)

    # Pipeline tasks run in their normal order; their .done markers are
    # dropped so they actually re-run.
    for task in PIPELINE_TASKS:
        if task in pipeline:
            dropped.add(task)
            order = order + [task]
    return order, dropped

class Env:
    def __init__(self, stage, workspace, debug=False):
        self.pkgname = stage.get("name")
        self.tmpdir = workspace.joinpath("packages")
        self.localdebsdir = workspace.joinpath("debs")
        self.dir = self.tmpdir.joinpath(f"{self.pkgname}")
        self.dldir = self.tmpdir.joinpath("dl")
        self.yamldir = stage.get("yamldir", "")
        self.sysrootdir = self.dir.joinpath("sysroot")
        self.builddir = self.dir.joinpath("build")
        self.outdir = self.dir.joinpath("out")
        self.installdir = self.outdir.joinpath("install")
        self.logdir = self.dir.joinpath("tmp/log")
        self.donedir = self.dir.joinpath("tmp/done")
        self.sourcedir = self.dir.joinpath("git")
        if stage.get("source"):
            self.sourcedir = self.sourcedir.joinpath(stage.get("source"))
        self.gitcachedir = self.dldir.joinpath("cache/git")
        self.vars = [["$B", str(self.builddir)],
                     ["$S", str(self.sourcedir)],
                     ["$O", str(self.installdir)],
                     ["$T", str(self.sysrootdir)],
                     ["$Y", str(self.yamldir)]]
        self.arch = "arm64"
        self.debinfo = stage.get("deb_info")
        if self.debinfo:
          self.arch = self.debinfo["arch"]
          if self.arch == "arm64":
            self.debinfo["rdeps"] = ", ".join(["libc6"] + [d.split("=")[0] if "=" in d else d for d in stage.get("rdeps", [])])
          else:
            self.debinfo["rdeps"] = ", ".join([d.split("=")[0] if "=" in d else d for d in stage.get("rdeps", [])])
          self.debinfo["bdeps"] = ", ".join([d.split("=")[0] if "=" in d else d for d in stage.get("bdeps", [])])
 
        self.debfiles_list = stage.get("debfiles")  # Expected to be a list or None

        # Look for packages in both the native task output and parent git directory
        self.debfiles_globs = [
            str(self.outdir.joinpath("*.deb")),
            str(self.sourcedir.parent.joinpath("*.deb"))
        ]

        self.always_dl_urls = ["localhost"]
        self.crosscompile = "aarch64-linux-gnu-"
        if platform.machine() == "aarch64":
          self.toolchain = []
        else:
          self.toolchain = ["gcc-" + self.crosscompile[:-1], "g++-" + self.crosscompile[:-1]]
        # Target and hardening flags for every package. debhelper only fills a
        # build-flag variable it finds unset and MakeDebBuild exports all of
        # them, so nothing outside this string and extra_cflags reaches the
        # compiler. The -U clears any earlier _FORTIFY_SOURCE (specs, CPPFLAGS)
        # so the -D below cannot collide. -mbranch-protection is forward-compat
        # only: PAC needs Armv8.3 and BTI Armv8.5, so the A65 runs the hints as
        # NOPs. -fcf-protection is x86-only.
        self.archflags = (
            "-mtune=cortex-a65 -march=armv8.2-a+crypto -mabi=lp64 "
            "-mbranch-protection=standard "
            "-fstack-protector-strong -fstack-clash-protection "
            "-U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=3 "
            "-Wformat -Wformat-security -Werror=format-security"
        )
        self.cc = self.crosscompile + "gcc"
        self.cxx = self.crosscompile + "g++"
        self.ld = self.crosscompile + "ld"
        self.strip = self.crosscompile + "strip"
        self.objdump = self.crosscompile + "objdump"
        self.objcopy = self.crosscompile + "objcopy"
        self.makeflags = f"-j {os.cpu_count()}"
        self.makeflags = self.makeflags + " " + self.replace_vars(stage.get("extra_makeflags", ""))
        self.odir = self.replace_vars(stage.get("odir", str(self.builddir)))
        # -ffile-prefix-map keeps the workspace path out of DWARF and __FILE__,
        # which -g would otherwise bake into every binary. It maps the whole
        # package dir, not just the sources: __FILE__ from a sysroot header
        # (lttng/tracepoint.h) reaches .rodata and survives dh_strip. -v is per
        # translation unit and dominates the build log; keep it for --debug.
        base = (f"-O2 -g -pipe --sysroot={self.sysrootdir} "
                f"-ffile-prefix-map={self.dir}=.")
        if debug:
            base += " -v"
        # Sysroot headers must outrank the cross toolchain's own bundled
        # headers, so the custom SiMa kernel UAPI and libc unpacked into the
        # sysroot win over the stock linux-libc-dev-*-cross / libc6-dev-*-cross
        # ones. Plain -isystem does that but breaks libstdc++ include_next
        # (cstdlib -> stdlib.h): GCC drops the re-rooted default C dir as a
        # duplicate of the -isystem one, leaving no C dir after the C++ headers.
        # Hoist the compiler's own C++ dirs ahead of the sysroot (-nostdinc++
        # plus explicit re-add) to keep sysroot priority while leaving that C
        # dir in place for include_next. The re-add must use -I, not -isystem:
        # meson deletes -isystem args that match the compiler's default
        # include dirs (CLikeCompilerArgs.to_native), which would leave
        # -nostdinc++ with no C++ headers at all. -I still ranks ahead of the
        # -isystem sysroot dirs, and -nostdinc++ removes the dirs from the
        # standard list so GCC does not ignore the -I. The path must be
        # attached to the flag (-I<dir>, no space): meson reorders bare -I
        # tokens away from their path argument (it pairs split forms only
        # for -isystem), which breaks every link check downstream.
        sysinc = (f"-isystem {self.sysrootdir}/usr/include/ "
                  f"-isystem {self.sysrootdir}/usr/include/aarch64-linux-gnu")
        cxxdirs = self.cxx_std_include_dirs()
        hoist = f"-nostdinc++ {' '.join(f'-I{d}' for d in cxxdirs)}" if cxxdirs else ""
        # Preprocessor-only: debhelper's cmake buildsystem appends CPPFLAGS to
        # CFLAGS/CXXFLAGS, so keeping the codegen set out avoids listing every
        # arch and hardening flag twice.
        self.cppflags = f"--sysroot={self.sysrootdir} {sysinc}"
        # Full RELRO, ahead of extra_ldflags so a package can still override.
        # -z now makes an unresolvable symbol fail at load, not at first call.
        # -z nodlopen is unusable: gst plugins and libcamera IPAs are dlopen'd.
        harden_ldflags = "-Wl,-z,relro -Wl,-z,now -Wl,-z,noexecstack"
        self.cflags = f"{base} {sysinc} {self.archflags} " + self.replace_vars(stage.get("extra_cflags", ""))
        self.cxxflags = f"{base} {hoist} {sysinc} {self.archflags} " + self.replace_vars(stage.get("extra_cxxflags", ""))
        self.ldflags = f"{harden_ldflags} " + self.replace_vars(stage.get("extra_ldflags", ""))
        self.hostcc = "gcc"
        self.hostcxx = "g++"
        self.env_extra = {}
        for e in stage.get("env_extra", []):
            e = self.replace_vars(e)
            self.env_extra[e.split("=", 1)[0]] = e.split("=", 1)[1]

    def cxx_std_include_dirs(self):
        """C++ standard header directories of self.cxx, in search order.

        Queried from the compiler itself so the paths stay correct for both
        the native and the cross toolchain layout. Empty when the compiler
        is unavailable or ships no C++ headers (e.g. bare-metal arm-none-eabi).
        """
        try:
            out = subprocess.run([self.cxx, "-x", "c++", "-E", "-v", "-"],
                                 stdin=subprocess.DEVNULL, capture_output=True,
                                 text=True)
        except OSError:
            return []
        dirs = []
        collect = False
        for line in out.stderr.splitlines():
            if line.startswith("#include <...> search starts here"):
                collect = True
            elif line.startswith("End of search list"):
                break
            elif collect and "/c++" in line:
                dirs.append(line.strip())
        return dirs

    def replace_vars(self, s):
        for v in self.vars:
            s = s.replace(v[0], v[1])
        return s

    def get_allowed_package_names(self) -> list[str] | None:
        """Parses the raw YAML entries into unified base package name tokens."""
        if not self.debfiles_list:
            return None
        allowed = []
        for item in self.debfiles_list:
            name = os.path.basename(self.replace_vars(item))
            if name.endswith('.deb'):
                name = name[:-4]
            name = name.split('_')[0]
            if name not in allowed:
                allowed.append(name)
        return allowed

    def is_package_allowed(self, pkgname: str) -> bool:
        """Return True if pkgname is selected by the debfiles list (None means
        no filter, so everything is allowed). A token matches either the exact
        package name or any name carrying it as a dash-separated prefix, so a
        stable token like 'linux-image' selects the version-bearing
        'linux-image-6.18.3-modalix' without matching unrelated 'linux-imagex'.
        """
        allowed = self.get_allowed_package_names()
        if allowed is None:
            return True
        return any(pkgname == a or pkgname.startswith(a + "-") for a in allowed)

    def get_deb_build_flags(self) -> tuple[list[str], list[str]]:
        """Calculates compilation environment flags depending on target exclusions."""
        deb_build_options = ["nocheck"]
        dh_options = []

        allowed_pkgs = self.get_allowed_package_names()
        if allowed_pkgs is not None:
            has_dbgsym = False

            for pkg in allowed_pkgs:
                if pkg.endswith("-dbgsym"):
                    has_dbgsym = True

            # We still turn off dbgsym generation to save time and disk space if not needed
            if not has_dbgsym:
                deb_build_options.append("noautodbgsym")

            # NOTE: We deliberately DO NOT apply DH_OPTIONS="-p..." here.
            # Many monolithic Makefiles fail to link if certain packages are skipped
            # during dh_auto_build. Instead, we let dpkg-buildpackage compile everything
            # normally, and our Package class will simply delete the unrequested .deb files.

        return deb_build_options, dh_options

class Task:
    def __init__(self, name, env, stage):
        self.name = name
        self.env = env
        self.cmds = []
        self.appcmds = []
        self.stage = stage
        self.env.logdir.mkdir(parents=True, exist_ok=True)
        self.env.donedir.mkdir(parents=True, exist_ok=True)

        self.init_log()

        for cmd in stage.get(name + "_prepend", []):
            c = []
            for i in cmd.split():
                c.append(env.replace_vars(i))
            self.cmds.append(c)
        for cmd in stage.get(name + "_append", []):
            c = []
            for i in cmd.split():
                c.append(env.replace_vars(i))
            self.appcmds.append(c)

    def init_log(self):
        # Console output comes from propagation to the root logger (set up
        # in sbp.log through the shared rich Console); a direct handler here
        # would print every message twice and garble the status spinner.
        self.logging = logging.getLogger(f"{self.env.pkgname}.{self.name}")
        self.logging.setLevel(logging.DEBUG)
        self.file_handler = logging.FileHandler(self.env.logdir.joinpath(f"{self.name}.log"), mode="w")
        self.file_handler.setLevel(logging.DEBUG)
        self.logging.addHandler(self.file_handler)

    def run(self, args):
        raise Exception("Task is not implemented")


class Fetch(Task):
    def download(self, source, branch, path):
        """Fetch a file from a specific site."""
        if utils.run_command(["git", "clone", "--jobs", f"{os.cpu_count()}", "-b", branch, source, path])[0]:
            raise Exception("Can't fetch git project")
    
    @staticmethod
    def get_last_commit_from_remote(git_url: str, branch: str) -> str|None:
        status, output = utils.run_command(['git', 'ls-remote', git_url])
        
        if status != 0:
            return None
        
        # Lines not of the form <sha>\t<ref> (e.g. the Bitbucket SSH host-move
        # banner, which run_command merges from stderr) are skipped.
        for line in output.split('\n'):
            fields = line.split('\t')
            if len(fields) != 2:
                continue
            hash, branch_name = fields
            if branch_name == f'refs/heads/{branch}':
                return hash
        
        return None

    def cache_path(self, source, commit):
        key = re.sub(r"[^A-Za-z0-9._-]", "_", source)
        return self.env.gitcachedir.joinpath(key, commit)

    def run(self, args):
        sources = args["url"]
        branch = args["branch"]
        gitsm = args["gitsm"]
        commit = args["commit"]
        self.logging.info(f"commit: {commit}")
        remote_last_commit = Fetch.get_last_commit_from_remote(sources, branch) if commit is None else commit
        self.logging.info(f"remote_last_commit: {remote_last_commit}")

        bypass_cache = os.environ.get("GIT_CACHE_BYPASS", "").lower() in ("1", "true", "yes")

        if sources:
            for source in sources.split():
                if source.startswith("http") or source.startswith("https") or source.startswith("ssh"):
                    sourcedir = self.env.dir.joinpath("git")
                else:
                    sourcedir = self.env.dir.joinpath("files")
                if sourcedir.exists():
                    self.logging.info(f"Found older {sourcedir} removing.")
                    shutil.rmtree(sourcedir)
                is_git = source.startswith("http") or source.startswith("https") or source.startswith("ssh")
                cached = self.cache_path(source, commit or remote_last_commit) if is_git and (commit or remote_last_commit) and not bypass_cache else None
                self.logging.info(f'cached: {cached}')
                if cached and cached.is_dir():
                    self.logging.info(f"Using cached source for {source}@{commit} from {cached}.")
                    shutil.copytree(cached, sourcedir, symlinks=True)
                    continue
                sourcedir.mkdir(parents=True, exist_ok=True)
                if is_git:
                    self.download(source, branch, sourcedir)
                if commit:
                    curr_dir = os.getcwd()
                    os.chdir(sourcedir)
                    if utils.run_command(["git", "checkout", commit])[0]:
                        raise Exception("Can't checkout to a commit")
                    os.chdir(curr_dir)
                if gitsm:
                    curr_dir = os.getcwd()
                    os.chdir(sourcedir)
                    if utils.run_command(["git", "submodule", "update", "--init", "--recursive"])[0]:
                        raise Exception("Can't initialize git submodules")
                    os.chdir(curr_dir)
                if cached:
                    self.logging.info(f"Caching source for {source}@{commit} to {cached}.")
                    cached.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(sourcedir, cached, symlinks=True)
        else:
            self.logging.info("Sources are not provided.")

        #Run fetch_append commands
        for cmd in self.appcmds:
            if utils.run_command(cmd)[0]:
                raise Exception("Post fetch commands failed")


class Patch(Task):
    def run(self, args):
        patches = args
        if not patches:
            return
        curr_dir = os.getcwd()
        os.chdir(self.env.sourcedir)
        for p in patches:
            if utils.run_command(["git", "apply", f"{curr_dir}/{p}"])[0]:
                raise Exception("Can't apply patch")
        os.chdir(curr_dir)


class Pull(Task):
    def run(self, args):
        curr_dir = os.getcwd()
        os.chdir(self.env.sourcedir)
        if utils.run_command(["git", "pull", "--rebase"])[0]:
            raise Exception("Can't do git pull")
        os.chdir(curr_dir)


class PrintTasks(Task):
    def run(self, args):
        self.logging.info(f"List of tasks running for package build:\n\t\t{args[0]}")
        self.logging.info(f"List of tasks that can be executed only from command line:\n\t\t{args[1]}")


class Clean(Task):
    def run(self, args):
        if self.env.dir.exists():
            shutil.rmtree(self.env.dir)
        # Restore the log/done dirs created at Task construction so tasks
        # that run after a forced clean (e.g. -t clean+) can write their
        # logs and done markers.
        self.env.logdir.mkdir(parents=True, exist_ok=True)
        self.env.donedir.mkdir(parents=True, exist_ok=True)

class PopDeps(Task):
    def get_candidate(self, cache, dep):
        try:
            if "=" in dep:
                checkdep = dep.split("=")[0]
                version = dep.split("=")[1]
                tdeps = []
                for c in cache[checkdep].versions:
                    if version in c.version:
                        return c
            else:
               return cache[dep].candidate
        except KeyError as e:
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

    def log_dep_tree(self, roots, graph):
        """Log the whole transitive .deb dependency tree at debug level.

        Every node is expanded once: a package already printed elsewhere in
        the tree is marked '(see above)' and one that points back into its
        own ancestry '(cycle)', so the runtime cycles apt tolerates cannot
        make this output unbounded.
        """
        lines = []
        expanded = set()

        def walk(dep, prefix, path):
            deps = graph.get(dep, [])
            for i, child in enumerate(deps):
                last = i == len(deps) - 1
                mark = ""
                if child in path:
                    mark = " (cycle)"
                elif child in expanded and graph.get(child):
                    mark = " (see above)"
                lines.append(f"{prefix}{'`-- ' if last else '|-- '}{child}{mark}")
                if mark:
                    continue
                expanded.add(child)
                walk(child, prefix + ("    " if last else "|   "), path | {child})

        for root in roots:
            lines.append(root)
            expanded.add(root)
            walk(root, "", {root})

        self.logging.debug(
            f"Dependency tree of {self.env.pkgname} "
            f"({len(roots)} direct, {len(graph)} .debs in total):\n"
            + "\n".join(lines))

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
        deb_file = self.env.dldir.joinpath(dep + ".deb")
        # Download to a temporary name and rename into place on success:
        # wget -O truncates its output before connecting, so a failed
        # attempt must not destroy a previously cached .deb or leave a
        # truncated file for the extract step to trip over.
        part_file = self.env.dldir.joinpath(dep + ".deb.part")
        cmd = ["wget", uri, "-O", part_file]
        # wget aborts immediately on TLS handshake errors (no --tries
        # retry), so retry the whole command for transient mirror/CDN
        # failures instead of failing the build on the first one.
        for attempt in range(1, 4):
            ret, log = utils.run_command(cmd)
            if ret == 0:
                break
            self.logging.warning(
                f"Downloading dependency {dep} failed (attempt {attempt}/3):\n{log}")
            time.sleep(5 * attempt)
        else:
            part_file.unlink(missing_ok=True)
            raise Exception(f"Failed to download dependency {dep} from {uri}")
        part_file.rename(deb_file)
        touch = True
        for always in self.env.always_dl_urls:
            if always in uri:
                touch = False
                break
        if touch:
            done_file.write_text(candidate.version)

    def run(self, args):
        deps = args
        cache = apt.Cache()

        self.env.sysrootdir.mkdir(parents=True, exist_ok=True)

        usr_lib = self.env.sysrootdir / 'usr' / 'lib'
        usr_lib.mkdir(parents=True, exist_ok=True)
        lib = self.env.sysrootdir / 'lib'
        # Tolerate re-runs over an existing sysroot (e.g. resuming after a
        # failed deps task): the symlink or dir is already in place.
        if not lib.is_symlink() and not lib.is_dir():
            lib.symlink_to(usr_lib, target_is_directory=True)

        self.env.dldir.mkdir(parents=True, exist_ok=True)
        hostdeps = [dep for dep in deps if not ":" in dep]
        targetdeps = [dep for dep in deps if ":" in dep]

        # Installing host dependencies. cache.commit() takes the dpkg lock and
        # can only run as root; apt-get can be sudo'd, and only if any missing.
        missing = []
        for dep in hostdeps:
            try:
                pkg = cache[dep]
            except KeyError:
                # Not a directly installable package. A virtual package (e.g.
                # 'debhelper-compat', provided by debhelper, which the build
                # image already carries) is satisfied by its provider, so skip
                # it quietly; anything else is a genuinely missing host tool.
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

        # Installing target dependencies
        graph = {}
        graph = self.add_deps(cache, targetdeps, graph)
        self.log_dep_tree(targetdeps, graph)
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
                # frequent group. A dep carrying extra qualifiers
                # ("<name>:<arch>:<arch>") names a variant the manifest does not
                # produce; such cross-arch deps, virtual packages, arch:all
                # lookups and renamed upstream debs never resolved here and stay
                # tolerated.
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

        #Run deps_append commands
        for cmd in self.appcmds:
            if utils.run_command(cmd)[0]:
                raise Exception("Post deps commands failed")

class Package(Task):
    def run(self, args):
        control_template = Template("Package: $pkg\n\
Version: $version\n\
Codename: $codename\n\
Architecture: $arch\n\
Maintainer: $maintainer\n\
Installed-Size: $size\n\
Depends: $rdeps\n\
Build-Depends: $bdeps\n\
Section: $section\n\
Priority: $priority\n\
Homepage: $homepage\n\
Description: $description\n\
")
        build_type = os.environ.get("BUILD_TYPE", "custom")
        codename = self.stage.get("codename", "")
        if self.env.debinfo:
            subs = self.env.debinfo
            subs["homepage"] = subs.get("homepage", "https://sima.ai")
            subs["priority"] = subs.get("priority", "optional")
            subs["codename"] = codename
            subs["pkg"] = self.env.pkgname
            # Installed-Size is in KiB
            subs["size"] = (sum(f.stat().st_size for f in self.env.installdir.glob('**/*') if f.is_file()) + 1023) // 1024
            build_number = os.environ.get("BUILD", "0")
            build_time = os.environ.get("BUILDTIME", datetime.now().strftime('%Y%m%d%H%M'))
            if args["use_elxrconfig_git"]:
                source = "./"
            else:
                source = self.env.sourcedir
            result = utils.run_command(["git",  "-C", source, "rev-parse", "--short", "HEAD"])
            if result[0]:
                raise Exception("Can't calculate package's hash")
            hash = result[1]
            versions = {
                "release": f"{subs['version']}",
                "pre-release": f"{subs['version']}~pre{build_number}",
                "daily": f"{subs['version']}~git{build_time}.{hash}-{build_number}",
                "custom": f"{subs['version']}~git{build_time}.{hash}-{build_number}",
            }
            if args["force_release"]:
                version_type = "release"
            else:
                version_type = build_type
            subs["version"] = versions[version_type]
            fullname = f"{self.env.pkgname}_{subs['version']}_{subs['arch']}"
            locked_rdeps = ""
            if args["lock_deps_version"]:
                for d in self.env.debinfo["rdeps"].split(", "):
                    dep = d
                    if not ":" in dep:
                        dep += ":arm64"
                    res = utils.run_command(["apt-cache", "policy", dep])
                    if res[0]:
                        raise Exception("Failed to detect exact version of dependency")
                    for l in res[1].splitlines():
                        if l.startswith("  Candidate: "):
                            if len(locked_rdeps) != 0:
                                locked_rdeps += ", "

                            if build_type == "custom" or build_type == "daily":
                                locked_rdeps += f"{d} (>= {l.replace('  Candidate: ', '')})"
                            else:
                                locked_rdeps += f"{d} (= {l.replace('  Candidate: ', '')})"
                            break
                self.env.debinfo["rdeps"] = locked_rdeps
            for c in self.cmds:
                if utils.run_command(c)[0]:
                    raise Exception("Pre package commands failed")
            workdir = self.env.outdir.joinpath("pkg")
            debdir = workdir.joinpath("DEBIAN")
            if workdir.exists():
                shutil.rmtree(workdir)
            workdir.mkdir(parents=True, exist_ok=True)
            debdir.mkdir(parents=True, exist_ok=True)
            with open(f"{str(debdir)}/control", "w") as control_file:
                control_file.write(control_template.safe_substitute(subs))
            if utils.run_command(["cp", "-r", f"{str(self.env.installdir)}/.", str(workdir)])[0]:
                raise Exception("Copying artifacts to a package failed")
            if utils.run_command(["dpkg-deb", "--deb-format=2.0", "--build", str(workdir), self.env.outdir.joinpath(f"{fullname}.deb")])[0]:
                raise Exception("Building debian package failed")
            shutil.rmtree(workdir)
            self.logging.info(f"Completed generation of {str(self.env.outdir)}/{fullname}.deb for {self.env.pkgname}")

        repo = os.environ.get("REPO_PUSH", "http://localhost")
        server = repo.split("/")[2]
        local = "localhost" in server
        user = os.environ.get("USER", "anonymous")
        ssh_prefix = ["ssh", f"{user}@{server}"]  # the server's host key must be known
        repo_root = os.environ.get("REPO_ROOT", "/var/www/html/deb/") + build_type

        # Find all generated deb packages
        all_found_debs = []
        for g in self.env.debfiles_globs:
            all_found_debs.extend(glob.glob(g, recursive=True))
        all_found_debs = list(set(all_found_debs))

        for f in all_found_debs:
            pkgname = os.path.basename(f).split("_")[0]

            # Filter packages via allowed tokens
            if not self.env.is_package_allowed(pkgname):
                utils.run_command(["rm", f])  # Purge skipped outputs to avoid pollution
                continue

            if local:
                # The local repository lives under /var/www and is root-owned,
                # so an unprivileged build publishes through sudo.
                cmd = utils.sudo_cmd(["reprepro", "-b", f"{repo_root}", "-C", "non-free", "includedeb", f"{codename}", f"{f}"])
                remove_cmd = utils.sudo_cmd(["reprepro", "-b", f"{repo_root}", "-C", "non-free", "remove", f"{codename}", f"{pkgname}"])
            else:
                if utils.run_command(ssh_prefix + ["mkdir", "-p", f"/tmp/{user}"])[0]:
                    raise Exception("Creating temp folder on server failed")
                if utils.run_command(["scp", f"{f}", f"{user}@{server}:/tmp/{user}"])[0]:
                    raise Exception("Uploading file to server temp folder on server failed")
                cmd = ssh_prefix + ["reprepro", "-b", f"{repo_root}", "-C", "non-free", "includedeb", f"{codename}", f"/tmp/{user}/{os.path.basename(f)}"]
                remove_cmd = ssh_prefix + ["reprepro", "-b", f"{repo_root}", "-C", "non-free", "remove", f"{codename}", f"{pkgname}"]
            res = run_repo_command(cmd)
            if res:
                if res == 254:
                    # A package with this version already exists in the repo but with
                    # different content (reprepro refuses to overwrite it). Remove the
                    # stale entry and re-add so the freshly built package replaces it.
                    logging.warning(f"{pkgname} with this version already exists with different content; overwriting")
                    if run_repo_command(remove_cmd):
                        raise Exception(f"Failed to remove existing {pkgname} from repo")
                    res = run_repo_command(cmd)
                    if res:
                        raise Exception(f"Adding deb file to repo failed with error {res}")
                    logging.info(f"Added {f} to repo (overwrote existing version)")
                elif res:
                    raise Exception(f"Adding deb file to repo failed with error {res}")
            else:
                self.logging.info(f"Added {f} to repo")
            if not local:
                if utils.run_command(ssh_prefix + ["rm", f"/tmp/{user}/{os.path.basename(f)}"])[0]:
                    raise Exception("Failed to remove deb file from /tmp folder")
            if args["localdebs"]:
                if utils.run_command(["install", "-D", f, self.env.localdebsdir.joinpath(os.path.basename(f))])[0]:
                    raise Exception("Can't create local copy of debian package")
            utils.run_command(["rm", f])

        utils.apt_update(self.logging)
        self.logging.info(f"Completed adding of packages for {self.env.pkgname} to repo")


class Builder:
    def __init__(self, stage, state):
        self.logging = logging.getLogger(__name__)

        self.env = Env(stage, state.workspace, debug=getattr(state, "debug", False))
        self.env.manifest_pkgs = getattr(state, "manifest_packages", set())
        self.env.manifest_debs = getattr(state, "manifest_debs", set())
        self.forcetasks = state.tasks
        self.tasks = []
        self.args = {}

        # All following parameters can be redefined by a specific build system
        # Tasks order (plan_order works off PIPELINE_TASKS directly, so a
        # build system redefining this one must be taught there too)
        self.order = list(PIPELINE_TASKS)
        # Tasks that run only from force
        self.forcedtasks = ["printtasks", "clean", "buildclean", "pull"] + list(REBUILD_MODES)

        # Parsing fetch arguments
        self.args["fetch"] = {}
        self.args["fetch"]["url"] = stage.get("url", "")
        self.args["fetch"]["branch"] = stage.get("branch", "master")
        self.args["fetch"]["gitsm"] = stage.get("gitsm", False)
        self.args["fetch"]["commit"] = stage.get("commit-id")

        # Parsing patch arguments
        self.args["patch"] = stage.get("patches", [])

        # Parsing build dependency arguments
        self.args["deps"] = self.env.toolchain
        self.args["deps"] = self.args["deps"] + stage.get("bdeps", [])

        # The build sysroot is populated from build dependencies only. Runtime
        # deps are not build inputs: they are recorded in the produced .deb's
        # Depends (see debinfo["rdeps"]) and resolved at image-assembly time,
        # so they are not staged here. libc6 is the one runtime base library
        # the cross toolchain always needs present to link.
        if platform.machine() == "aarch64" and self.env.arch == "arm64":
            platext = ""
        else:
            platext = f":{self.env.arch}"
        if self.env.arch == "arm64":
          self.args["deps"] = self.args["deps"] + [f"libc6{platext}"]

        # Package arguments
        self.args["package"] = {}
        self.args["package"]["use_elxrconfig_git"] = "url" not in stage
        self.args["package"]["force_release"] = stage.get("only_release_version", False)
        self.args["package"]["lock_deps_version"] = stage.get("lock_deps_version", False)
        self.args["package"]["localdebs"] = state.localdebs

        # PrintTasks arguments - list of supported tasks
        self.args["printtasks"] = [self.order, self.forcedtasks]

        # Pull arguments - empty for now
        self.args["pull"] = None

        # Clean arguments - empty for now
        self.args["clean"] = None

        # Add common tasks
        self.tasks = self.tasks + [Fetch("fetch", self.env, stage)]
        self.tasks = self.tasks + [Patch("patch", self.env, stage)]
        self.tasks = self.tasks + [PopDeps("deps", self.env, stage)]
        self.tasks = self.tasks + [Package("package", self.env, stage)]
        self.tasks = self.tasks + [PrintTasks("printtasks", self.env, stage)]
        self.tasks = self.tasks + [Pull("pull", self.env, stage)]
        self.tasks = self.tasks + [Clean("clean", self.env, stage)]

        # Configure, build, install should be implemented by specific build system builder

    def get_order(self):
        order, dropped = plan_order(self.forcetasks, self.env.donedir)
        for task in dropped:
            self.env.donedir.joinpath(task + ".done").unlink(missing_ok=True)
        return order

    def run(self):
        if self.forcetasks:
            # Force build tasks
            order = self.get_order()
        else:
            # Normal build
            order = self.order
        logging.info(f"Do tasks {order} for {self.env.pkgname}")
        progress.package_tasks(len(order))
        for task_name in order:
            for task in self.tasks:
                if task_name == task.name:
                    if not self.env.donedir.joinpath(task_name + ".done").exists():
                        with progress.running_task(self.env.pkgname, task_name):
                            utils.set_logger(task.logging)
                            try:
                                # if 'clean' was performed befor task, log needs to re-init
                                task.init_log()
                                task.run(self.args.get(task_name))
                            except Exception as e:
                                progress.stop()
                                print(f"The content of {self.env.logdir.joinpath(f'{task_name}.log')}")
                                with open(f"{self.env.logdir.joinpath(f'{task_name}.log')}", "r") as log_file:
                                    print(log_file.read())
                                die(f"Failed to run {task_name}: {e}")
                        self.logging.info(f"Task '{task_name}' completed successfully")
                        if task_name in self.order:
                            self.env.donedir.joinpath(task_name + ".done").touch()
                    else:
                        self.logging.info(f"Task '{task_name}' is done, skipping execution")
                        progress.task_skipped()
