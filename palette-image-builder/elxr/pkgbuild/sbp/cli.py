"""
Copyright (c) 2024 Wind River Systems, Inc.
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

The ``sbp`` command-line interface. The ``package`` subcommand and its options
are carried over from SiMa.ai's rucksack ``package.py`` / ``packageoptions.py``
patch files, now exposed under the dedicated ``sbp`` entry point. Those derive
from Wind River's rucksack (``rucksack/cmd/build.py``, ``options.py`` and
``__init__.py``): the package command's error handling, ``pass_state`` and the
workspace, config and debug option callbacks, modified by SiMa.ai.
"""

import errno
import os
import pathlib
import shutil
import sys

import click
import logging

from sbp import mirror
from sbp.build import Build
from sbp.config import (GROUPS, IMPORTABLE_GROUPS, PIPELINE_TASKS, load_config,
                        load_package_groups, validate_config)
from sbp.log import setup_log
from sbp.state import State
from sbp.modules.builder import Env, GitStateUnknown, is_source_outdated
from sbp.progress import progress
from sbp.utils import run_command


pass_state = click.make_pass_decorator(State, ensure=True)


def workspace_status(workspace, name):
    """Last build task completed for a package, from its done-markers in the
    workspace (``-`` when none have completed, e.g. never built or cleaned)."""
    donedir = workspace / "packages" / name / "tmp" / "done"
    status = "-"
    for task in PIPELINE_TASKS:
        if (donedir / f"{task}.done").exists():
            status = task
    return status


def workspace_option(f):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        state.workspace = pathlib.Path(value)
        return value

    return click.option(
        "--workspace",
        type=click.Path(file_okay=False, dir_okay=True),
        help=(
            "Path to the workspace folder used to store all build artifacts "
            "(sources, build trees, generated .debs and done-markers)."
        ),
        default="/var/tmp/rucksack",
        envvar="SBP_WORKSPACE",
        show_default=True,
        callback=callback,
        required=False,
    )(f)


def config_option(f):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        state.config = pathlib.Path(value)
        return value

    return click.option(
        "-c",
        "--config",
        type=click.Path(exists=True, file_okay=True, readable=True, dir_okay=False),
        help=(
            "Path to the package manifest (YAML) listing the packages to build. "
            "Relative paths inside the manifest are resolved from its directory."
        ),
        nargs=1,
        default="configs/packages/packages.yaml",
        show_default=True,
        callback=callback,
        required=False,
    )(f)


def packages_option(f):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        state.packages = [
            (p[:-1], True) if p.endswith("+") else (p, False)
            for p in value.split(",")
            if p
        ]
        return value

    return click.option(
        "-p",
        "--packages",
        help=(
            "Comma-separated list of packages to build (no spaces). Each entry is a "
            "substring of a package name, so 'lttng' selects lttng-modules-modalix; "
            "only packages of the selected groups (-g) match. If omitted, every "
            "package of those groups is built. Not-yet-built dependencies are added "
            "automatically and built first, in topological order. Append '+' to also "
            "build every package that (directly or indirectly) depends on it."
        ),
        nargs=1,
        default="",
        callback=callback,
        required=False,
    )(f)


def tasks_option(f):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        state.tasks = [
            (p[:-1], True) if p.endswith("+") else (p, False)
            for p in value.split(",")
            if p
        ]
        return value

    return click.option(
        "-t",
        "--tasks",
        help=(
            "Comma-separated list of tasks to force-run even if already completed "
            "(no spaces). Regular build tasks: fetch, patch, deps, configure, build, "
            "install, package. On-demand tasks: printtasks, clean, buildclean, pull, "
            "rebuilddeviated, rebuildupdated. Append '+' to run that task and all "
            "subsequent build tasks, e.g. 'configure+' == configure,build,install,"
            "package. If omitted, the normal build runs without forcing already-done "
            "tasks."
        ),
        nargs=1,
        default="",
        callback=callback,
        required=False,
    )(f)


def group_option(default="all", help_text=None):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        tokens = [t for t in value.split(",") if t]
        if "all" in tokens:
            state.groups = set(GROUPS)
        else:
            unknown = [t for t in tokens if t not in GROUPS]
            if unknown:
                raise click.BadParameter(
                    f"unknown group(s): {','.join(unknown)} "
                    f"(supported: all or any of {','.join(GROUPS)})")
            state.groups = set(tokens)
        return value

    def decorator(f):
        return click.option(
            "-g",
            "--group",
            help=help_text or (
                "Comma-separated package groups to build: frequent, rare, "
                "opensource, or 'all' (no spaces). When 'frequent' is selected "
                "without the rare/opensource groups, those are not built: their "
                ".debs are imported from the daily mirror (DAILY_MIRROR) into "
                "the local repository instead, so the image build still finds "
                "every package."
            ),
            default=default,
            show_default=True,
            callback=callback,
            required=False,
        )(f)

    return decorator


def localdebs_option(f):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        state.localdebs = value
        return value

    return click.option(
        "-l",
        "--localdebs",
        help=(
            "In addition to publishing to the repository, keep a local copy of each "
            "generated .deb in the 'debs' folder of the workspace. Useful for "
            "deploying a .deb directly to a board instead of pulling it from the "
            "Debian mirror."
        ),
        is_flag=True,
        callback=callback,
    )(f)


def fetch_deps_option(f):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        state.fetch_deps = value
        return value

    return click.option(
        "--fetch-deps",
        help="Fetch dependencies from the daily mirror (DAILY_MIRROR) instead of building them from sources.",
        is_flag=True,
        callback=callback,
    )(f)


def ccache_option(f):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        state.ccache = value
        return value

    return click.option(
        "--ccache/--no-ccache",
        help=(
            "Route compilers through ccache so unchanged translation units "
            "are restored from cache instead of recompiled. The cache lives "
            "in the 'ccache' folder of the workspace unless CCACHE_DIR is "
            "set. Requires the ccache package. Pass --no-ccache to compile "
            "everything from scratch."
        ),
        default=True,
        show_default=True,
        envvar="SBP_CCACHE",
        callback=callback,
    )(f)


def setup_ccache(workspace):
    """Prepend the ccache masquerade dir to PATH so every module's compiler
    (bare names like aarch64-linux-gnu-gcc, resolved via PATH by make,
    cmake and dpkg-buildpackage alike) transparently goes through ccache."""
    masquerade = "/usr/lib/ccache"
    if not shutil.which("ccache") or not os.path.isdir(masquerade):
        logging.warning("ccache is enabled but not installed; "
                        "building without it")
        return
    os.environ["PATH"] = masquerade + ":" + os.environ.get("PATH", "")
    os.environ.setdefault("CCACHE_DIR", str(workspace.joinpath("ccache")))
    os.environ.setdefault("CCACHE_MAXSIZE", "10G")
    # Without the pch sloppiness every compilation that uses a CMake
    # precompiled header (e.g. swsoc-video-codec) is uncacheable.
    os.environ.setdefault("CCACHE_SLOPPINESS", "pch_defines,time_macros")
    logging.info(f"ccache enabled, cache dir {os.environ['CCACHE_DIR']}")


def force_option(f):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        state.force = value
        return value

    return click.option(
        "-f",
        "--force",
        help=(
            "Re-import the selected packages from the mirror even when they "
            "are already in the local repository, replacing the local copy "
            "with the mirror's version (use after the mirror was updated)."
        ),
        is_flag=True,
        callback=callback,
    )(f)


def dry_run_option(f):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        state.dry_run = value
        return value

    return click.option(
        "--dry-run",
        help=(
            "Report the packages a run would build, in build order, and the "
            "tasks each one would run, then stop. Nothing is built, no "
            "package folder or done-marker is touched and nothing is "
            "imported from the mirror. Handy to preview a forced run "
            "(-t build, -t build+) or a rebuild (-t rebuilddeviated / "
            "rebuildupdated) before it wipes anything."
        ),
        is_flag=True,
        callback=callback,
    )(f)


def debug_option(f):
    def callback(ctxt, param, value):
        state = ctxt.ensure_object(State)
        state.debug = value
        return value

    return click.option(
        "--debug",
        help="Enable verbose debug logging.",
        is_flag=True,
        callback=callback,
    )(f)


@click.group()
@workspace_option
def cli(workspace):
    """sbp - SiMa.ai Build Package.

    Build Debian (.deb) packages from SiMa.ai package manifests and publish them
    to the configured reprepro repository.
    """


PACKAGE_EPILOG = """\
\b
Build pipeline (tasks run in this order):
  fetch      clone/checkout the package sources
  patch      apply patches to the sources
  deps       install build/runtime dependencies into the sysroot
  configure  configure the build (cmake/make/etc.)
  build      compile the package
  install    install build artifacts into a staging tree
  package    assemble the .deb and publish it to the repository

\b
On-demand tasks (run only when named via -t):
  printtasks  print all supported tasks
  clean       delete the whole package folder (sources, build, install, .debs)
  buildclean  run the project's "make clean"
  pull        git pull --rebase the package sources
  rebuilddeviated  rebuild packages whose sources drifted (wrong branch or
                   out of sync) and everything depending on them
  rebuildupdated   rebuild packages that fell behind their branch and
                   everything depending on them

\b
Forcing tasks (-t) re-runs tasks that already completed. A trailing '+' runs
that task and all subsequent build tasks, e.g. 'configure+' is the same as
'configure,build,install,package'.

\b
--dry-run reports the packages that would be built, in build order, and the
tasks each one would run (as resolved from -t and the done-markers already in
the workspace). It stops there: no package folder or done-marker is touched,
nothing is imported from the mirror and no task runs.

\b
Examples:
  sbp package -g all                                 build every package in the manifest, import nothing
  sbp package -g all -p linux                        the kernel ('linux' matches linux-modalix)
  sbp package -g all -p smifb,lttng -t clean+        the kernel-module packages, from scratch (a kernel
                                                     this workspace has not built is built first)
  sbp package -g all -p linux -t build+              re-run the kernel from the build task onwards
  sbp package -g all -p lttng --dry-run              list the packages and tasks that would run
  sbp package -g all -p smifb -l                     also keep .deb copies in the workspace's debs/
  sbp package -g all -t rebuildupdated --dry-run     list what a rebuild would touch
  sbp package -g all -t rebuildupdated               rebuild what fell behind its branch, and the
                                                     packages that depend on it
  sbp list                                           show each package's group and build state
  sbp --workspace /path/to/ws package -g all -p linux

\b
Relevant environment variables:
  SBP_WORKSPACE  workspace root (also settable with --workspace; default /var/tmp/rucksack)
  SBP_CCACHE     set to 0 to compile without ccache (same as --no-ccache);
                 ccache is used by default. CCACHE_DIR/CCACHE_MAXSIZE tune
                 the cache (default: the workspace 'ccache' folder, 10G)
  BUILD_TYPE     release | pre-release | daily | custom (version stamping)
  BUILD          build number used in the version string
  REPO_PUSH      where packages are published: http://localhost is the local
                 reprepro repository; another host is reached with ssh/scp
  REPO           apt base dependencies come from (REPO/deb/BUILD_TYPE) when
                 REPO_PULL is unset; when set, unbuilt dependencies are not built
  DAILY_MIRROR   apt repository imports come from: sbp import, --fetch-deps, and
                 the rare/opensource groups a run with frequent does not build;
                 no default
"""


@cli.command(
    help=(
        "Build Debian package(s) from a manifest.\n\n"
        "Resolves the package dependency graph, builds each package in "
        "topological order through the fetch/patch/deps/configure/build/install/"
        "package pipeline, and publishes the resulting .deb(s) to the repository."
    ),
    epilog=PACKAGE_EPILOG,
)
@pass_state
@config_option
@packages_option
@tasks_option
@group_option(default="frequent")
@localdebs_option
@fetch_deps_option
@ccache_option
@dry_run_option
@debug_option
def package(state, config, packages, tasks, group, localdebs, fetch_deps,
            ccache, dry_run, debug):
    if fetch_deps and not os.environ.get("DAILY_MIRROR"):
        raise click.UsageError("--fetch-deps fetches dependencies from DAILY_MIRROR, which is not set")
    try:
        setup_log(debug)
        if state.ccache:
            setup_ccache(state.workspace)
        Build(state).build()
    except KeyboardInterrupt:
        click.secho("\n" + ("Exiting at your request."))
        sys.exit(130)
    except BrokenPipeError:
        sys.exit()
    except OSError as error:
        if error.errno == errno.ENOSPC:
            sys.exit("error - No space left on device.")
        raise


def manifest_group_packages(state):
    """Yield (stage options, group, package entry) for every group of the
    manifest."""
    manifest = load_config(state.config)
    validate_config(manifest)
    for stage_list in manifest.get("stages", {}).values():
        for stage in stage_list:
            options = stage.get("options") or {}
            groups = load_package_groups(options)
            for group, entries in groups.items():
                for pkg in entries:
                    yield options, group, pkg


@cli.command(
    name="list",
    short_help="List the packages defined in a manifest.",
    help=(
        "Show every package of the manifest as a table - name, group, where "
        "it is sourced from, its local build progress, version and source "
        "branch - without building anything. The BUILD column previews what "
        "the default 'sbp package' would do: 'local' (a frequent package, or "
        "any package already built in the workspace, which a build keeps "
        "rather than re-importing) or 'remote' (a rare/opensource package "
        "fetched from the daily mirror). The STATUS column is the last build "
        "task completed in the local workspace, 'present' when the package is "
        "in the local repository without a local build (imported, or built "
        "then cleaned), or '-' when neither."
    ),
)
@pass_state
@config_option
@click.option(
    "--check-outdated",
    is_flag=True,
    help="Check remote repositories to see if local branches are out of sync.",
)
@debug_option
def list_packages(state, config, check_outdated, debug):
    if debug:
        setup_log(debug)
    entries = list(manifest_group_packages(state))
    codename = next((opts.get("codename") for opts, _, _ in entries), None)
    # Packages present in the local repository (best effort: a missing or
    # unreadable repo just leaves STATUS based on the workspace alone).
    repo_names = set()
    if codename:
        try:
            repo_names = mirror.local_packages(mirror.local_repo_basedir(),
                                               codename)
        except Exception:
            pass

    def process_packages():
        for options, grp, pkg in entries:
            popts = pkg["options"]
            name = popts.get("name") or "-"
            built = workspace_status(state.workspace, name)

            # STATUS: workspace build progress, else "present" if the .deb is in
            # the local repo (imported from the mirror or built then cleaned).
            if built != "-":
                status = built
            elif name in repo_names:
                status = "present"
            else:
                status = "-"

            env = Env(popts, state.workspace) if status != "-" else None
            branch = popts.get("branch") or "-"
            if status != "-":
                ret, tmp_branch = run_command(['git', '-C', str(env.sourcedir), 'symbolic-ref', '--short', 'HEAD'])
                if ret == 0:
                    branch = tmp_branch

            yield grp, popts, name, built, status, branch, env

    outdated_branches = set()
    unknown_branches = set()
    processed_data = []

    if check_outdated:
        with progress.scan(len(entries)) as step:
            for grp, popts, name, built, status, branch, env in process_packages():
                step(name)
                if branch != "-" and status != "-" and env:
                    log = logging.getLogger(name)
                    try:
                        if is_source_outdated(env.sourcedir, branch, log):
                            outdated_branches.add(name)
                    except GitStateUnknown as exc:
                        log.warning(f"Cannot determine git state: {exc}")
                        unknown_branches.add(name)
                processed_data.append((grp, popts, name, built, status, branch))
    else:
        for grp, popts, name, built, status, branch, env in process_packages():
            processed_data.append((grp, popts, name, built, status, branch))

    rows = []
    counts = {"local": 0, "remote": 0}

    for grp, popts, name, built, status, branch in processed_data:
        build = "local" if grp == "frequent" or built == "package" else "remote"
        counts[build] += 1

        if branch != "-" and name in outdated_branches:
            branch += "(outdated)"
        elif branch != "-" and name in unknown_branches:
            branch += "(unknown)"

        deb_info = popts.get("deb_info") or {}
        rows.append((
            name,
            grp,
            build,
            status,
            str(deb_info.get("version", "-")),
            branch
            ))

    header = ("NAME", "GROUP", "BUILD", "STATUS", "VERSION", "BRANCH")
    widths = [max(len(row[i]) for row in [header] + rows)
              for i in range(len(header))]
    for row in [header] + rows:
        click.echo("  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip())
    click.echo(f"\n{len(rows)} packages: {counts['local']} local, "
               f"{counts['remote']} remote")


@cli.command(
    name="import",
    short_help="Import packages from the daily mirror into the local repo.",
    help=(
        "Import the .debs of the selected groups (default: rare,opensource) "
        "from the daily mirror (DAILY_MIRROR) into the local reprepro "
        "repository instead of building them. Packages already present in "
        "the local repository are kept as they are, unless --force is given. "
        "Narrow the set with -p (substring match). 'sbp package' runs the "
        "same import automatically for unselected rare/opensource groups; "
        "this command is for repo-only workflows and refreshing packages "
        "after the mirror was updated."
    ),
)
@pass_state
@config_option
@packages_option
@group_option(
    default=",".join(IMPORTABLE_GROUPS),
    help_text=(
        "Comma-separated package groups to import (no spaces): rare, "
        "opensource, or 'all'."
    ),
)
@force_option
@debug_option
def import_packages(state, config, packages, group, force, debug):
    setup_log(debug)
    codename = None
    names = []
    producers = {}
    for options, grp, pkg in manifest_group_packages(state):
        if grp not in state.groups:
            continue
        name = pkg["options"]["name"]
        # -p selects by substring (the build-only '+' suffix is ignored here).
        if state.packages and not any(sub in name for sub, _ in state.packages):
            continue
        names.append(name)
        debfiles = pkg["options"].get("debfiles")
        if debfiles:
            # Fallback tokens for packages whose mirror Source field differs
            # from the config name (e.g. the kernel).
            producers[name] = list(debfiles)
        codename = codename or options.get("codename")
    if not names:
        click.echo("No matching packages to import for the selection.")
        return
    try:
        imported = mirror.import_missing(names, codename, force=state.force,
                                         producers=producers)
    except RuntimeError as error:
        sys.exit(f"error - {error}")
    # import_missing works at binary-package granularity (one source can build
    # several binaries), so report the binary count without deriving a
    # per-source "remainder" that could go negative.
    if state.force:
        click.echo(f"Imported {len(imported)} binary package(s) from the "
                   f"mirror for {len(names)} source(s); the rest were already "
                   f"current or kept.")
    else:
        click.echo(f"Imported {len(imported)} binary package(s) from the "
                   f"mirror for {len(names)} source(s); the rest were already "
                   f"present.")


if __name__ == "__main__":
    cli()
