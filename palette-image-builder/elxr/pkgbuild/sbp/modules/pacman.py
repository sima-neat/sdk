"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Package manager module: builds the dependency graph, computes the topological
build order and dispatches each package to its build module. Vendored from
pasha's ``pasha/modules/simaai/pacman.py`` with imports rewritten to ``sbp``
and the stevedore driver dispatch replaced by the in-process module registry.
"""

from collections import deque
from datetime import datetime
import logging
import shutil
import sys
import os
from typing import List

from omegaconf import OmegaConf

from sbp.config import IMPORTABLE_GROUPS, PIPELINE_TASKS, load_package_groups
from sbp.control import fetch_control, parse_control
from sbp.modules.graph import export_graphviz_deps
from sbp.modules.base import ModuleBase
from sbp.modules.builder import Env, GitStateUnknown, REBUILD_MODES, plan_order
from sbp.modules.registry import get_module
from sbp.progress import progress
from sbp import mirror
from sbp import utils


class PacMan(ModuleBase):
    """This is a class to manage simaai specific packages
    The class is initialized from packages.yaml, this is the custom simaai package builder
    and the interpolations associated with it from the build backend
    :class:`sbp.modules.pacman`

    :param state: A state is a context handle for the current parsing backend
    :param config:  The entire build config parsed with OmegaConf
    :param stage: The current build stage
    """
    def __init__(self, state, config, stage):
        self.state = state
        self.config = config
        self.stage = stage
        self.repo_env_value = os.environ.get("REPO")
        self.pkg_all = os.environ.get("PKG_ALL")
        self.rootfs = self.state.workspace.joinpath(f"{self.config.name}/rootfs")
        self.donedir = self.state.workspace.joinpath(f"packages")
        self.donepath = "/tmp/done/package.done"
        if not os.environ.get("BUILDTIME"):
            os.environ["BUILDTIME"] = datetime.now().strftime('%Y%m%d%H%M')

        self.package_configs = {}
        self.groups = load_package_groups(self.stage)
        self.state.manifest_packages = {
            p["options"].get("name")
            for entries in self.groups.values() for p in entries
        }
        selected = [p for group, entries in self.groups.items()
                    if group in self.state.groups for p in entries]
        # Rare/opensource groups left out of a build that includes the
        # frequent group are imported from the daily mirror instead of being
        # built, so the local repository still ends up with every package.
        # Single-group rebuilds (e.g. -g rare) import nothing.
        self.import_names = []
        if "frequent" in self.state.groups:
            self.import_names = [
                p["options"].get("name")
                for group, entries in self.groups.items()
                if group in IMPORTABLE_GROUPS and group not in self.state.groups
                for p in entries
            ]
        # The import prepares the local repo for an actual build. Pure
        # maintenance runs (e.g. -t clean, pull, printtasks - on-demand tasks
        # with no pipeline work) build nothing and must not trigger it.
        tasks = self.state.tasks
        self.will_build = (not tasks) or any(
            name in PIPELINE_TASKS or name in REBUILD_MODES or plus
            for name, plus in tasks)
        self.packages = self.package_config_load(selected)
        # Binary packages produced by a source, as declared in its
        # debian/control, keyed by manifest package name. Populated for
        # control-file packages so their produced .debs resolve correctly in
        # the dependency graph without having to touch their debfiles filter.
        self.control_produced = {}
        if self.will_build:
            self.derive_control_deps()
        self.dependency_graph = self.build_dependency_graph()
        modes = [t[0] for t in self.state.tasks if t[0] in REBUILD_MODES]
        # A rebuild wipes the workspace folder of every package it selects,
        # so their done-markers are gone by the time the build runs.
        self.rebuild_requested = bool(modes)
        if modes:
            self.dependency_graph = self.apply_rebuild(modes)
            # Consumed as a graph-level operation: strip them so the
            # per-package build below runs the normal pipeline instead of
            # hunting for a task by this name (there is none).
            self.state.tasks = [t for t in self.state.tasks
                                if t[0] not in REBUILD_MODES]
        elif self.state.packages:
            self.dependency_graph = self.apply_build_filter(self.state.packages)
            if not self.dependency_graph:
                logging.warning(
                    f"No package matches "
                    f"{','.join(p[0] for p in self.state.packages)} in the "
                    f"selected group(s) {','.join(sorted(self.state.groups))} "
                    f"- pick the package's group with -g (e.g. -g all)")
        try:
            self.build_order = self.topological_sort(self.dependency_graph)

            if self.state.fetch_deps:
                to_build = [name for name, _ in self.state.packages]

                to_fetch = [
                    item for item in self.build_order
                    if not any(pattern in item for pattern in to_build)
                ]

                self.import_names.extend(to_fetch)

                self.build_order[:] = [
                    item for item in self.build_order
                    if any(pattern in item for pattern in to_build)
                ]

        except ValueError as e:
            logging.error(f"Failed to compute build order: {e}")
            sys.exit(1)

        logging.info(f"Building packages in {self.build_order} order")

    def add_package_to_graph(self, graph, pkg, include_deps) -> dict:
        graph[pkg] = self.dependency_graph[pkg]
        for p in graph[pkg]:
            if p not in graph and not self.donedir.joinpath(f"{p}{self.donepath}").exists() and not self.repo_env_value:
                graph = self.add_package_to_graph(graph, p, include_deps)
        if include_deps:
            for p, deps in self.dependency_graph.items():
                if pkg in deps and p not in graph:
                    graph = self.add_package_to_graph(graph, p, include_deps)

        return graph

    def apply_build_filter(self, packages) -> dict:
        filtered_graph = {}
        # First, add only packages that match pattern
        for pkg in packages:
            for p in self.dependency_graph:
                if pkg[0] in p:
                    filtered_graph = self.add_package_to_graph(filtered_graph, p, pkg[1])

        # Second, add only dependencies from filtered list
        for pkg, deps in filtered_graph.items():
            filtered_graph[pkg] = [p for p in deps if p in filtered_graph]

        return filtered_graph

    def find_packages_to_rebuild(self, predicate) -> tuple:
        """Names of packages whose checked-out sources match `predicate`.

        :return: (matched, unknown) - the packages the predicate flagged, and
                 the ones whose git state could not be determined at all.
        """
        flagged = []
        unknown = []
        with progress.scan(len(self.package_configs)) as step:
            for name, config in self.package_configs.items():
                step(name)
                options = config.get("options")
                env = Env(options, self.state.workspace)
                log = logging.getLogger(name)
                try:
                    if predicate(env.sourcedir, options.get("branch", "master"), log):
                        flagged.append(name)
                except GitStateUnknown as exc:
                    log.warning(f"Cannot determine git state: {exc}")
                    unknown.append(name)
        return flagged, unknown

    def apply_rebuild(self, modes) -> dict:
        """Graph of packages to rebuild: every package flagged by one of the
        requested modes, processed in the order they were given, plus
        everything that (transitively) depends on them. Their workspace
        folders are wiped so the normal pipeline re-fetches and rebuilds
        them in topological order; a dry run only reports the graph and
        leaves the folders alone.

        Packages whose git state cannot be determined are rebuilt too: the
        rebuild re-fetches the checkout, which is also what fixes the usual
        cause (a stale, tracking-branch-less clone). Assuming they are up to
        date instead would drop them from a publishing build unnoticed."""
        rebuild_graph = {}
        verb = "Would rebuild" if self.state.dry_run else "Rebuilding"
        for mode in modes:
            predicate, label = REBUILD_MODES[mode]
            matched, unknown = self.find_packages_to_rebuild(predicate)
            if unknown:
                logging.warning(
                    f"Git state could not be determined for {len(unknown)} "
                    f"package(s) - rebuilding them rather than assuming they "
                    f"are up to date: {sorted(unknown)}"
                )
            flagged = [p for p in matched + unknown if p not in rebuild_graph]
            if not flagged:
                logging.info(f"No {label} packages found")
                continue
            known = set(rebuild_graph)
            for pkg in flagged:
                rebuild_graph = self.add_package_to_graph(rebuild_graph, pkg, True)
            dependents = sorted(set(rebuild_graph) - known - set(flagged))
            logging.info(
                f"{verb} {len(rebuild_graph) - len(known)} package(s):\n"
                f"{label.capitalize()}: {sorted(matched)}\n"
                f"Indeterminate: {sorted(unknown)}\n"
                f"Dependents: {dependents}"
            )

        if not rebuild_graph:
            logging.info("Everything is up to date")
            return rebuild_graph

        # Keep only edges that stay inside the rebuild set.
        for pkg, deps in rebuild_graph.items():
            rebuild_graph[pkg] = [p for p in deps if p in rebuild_graph]

        for pkg in rebuild_graph:
            pkgdir = self.donedir.joinpath(pkg)
            if pkgdir.exists():
                if self.state.dry_run:
                    logging.info(f"Would clean {pkgdir} for rebuild")
                    continue
                logging.info(f"Cleaning {pkgdir} for rebuild")
                shutil.rmtree(pkgdir)
        return rebuild_graph

    def _control_producer_index(self) -> dict:
        """Offline map of package -> the .deb names it produces, used to walk
        dependency edges before every control is fetched. ``debfiles`` (when
        declared) gives the exact names; otherwise the default
        ``<name>``/``-dev``/``-dbgsym`` trio, which matches the produced .deb
        prefix for the packages that omit debfiles. Refined with the exact
        produced set as each control is fetched."""
        index = {}
        for name, config in self.packages.items():
            debfiles = config["options"].get("debfiles")
            index[name] = (list(debfiles) if debfiles
                           else [name, f"{name}-dev", f"{name}-dbgsym"])
        return index

    def derive_control_deps(self) -> None:
        """Fill in dependencies for packages that declare none in their YAML.

        A package whose manifest carries neither ``bdeps`` nor ``rdeps`` keeps
        its dependency information in the ``debian/control`` of its source
        repository. Its control file is fetched (a single file, without cloning
        the repository) and its Build-Depends / runtime Depends are injected
        back into the manifest options as ``bdeps`` / ``rdeps`` so the
        dependency graph, the build order and the build-time dependency install
        all pick them up. The binary packages the source produces are recorded
        in :attr:`control_produced` for graph resolution.

        Fetching is lazy and transitive: it starts from the requested
        package(s) and follows their dependency edges to the producing
        packages, so ``sbp package -g <group> <pkg>`` only fetches the control
        of ``<pkg>`` and its (transitive) dependencies instead of every package
        in the group. A ``+pkg`` request (which also builds dependents) needs
        the reverse graph, so it -- like a whole-group build -- falls back to
        deriving every package.

        Packages that already declare bdeps/rdeps, that have no ``url`` (their
        sources are not a standalone git repository), or whose repository has
        no ``debian/control`` are followed but not fetched.
        """
        producer_debs = self._control_producer_index()

        def producer_of(dep):
            deb = dep.split(":", 1)[0].split("=", 1)[0]
            for pkg, debs in producer_debs.items():
                for tok in debs:
                    if deb == tok or deb.startswith(tok + "-"):
                        return pkg
            return None

        if self.state.packages and not any(plus for _, plus in self.state.packages):
            queue = deque(name for name in self.packages
                          if any(pat in name for pat, _ in self.state.packages))
        else:
            queue = deque(self.packages)

        visited = set()
        while queue:
            name = queue.popleft()
            if name in visited:
                continue
            visited.add(name)
            options = self.packages[name]["options"]
            if (not options.get("bdeps") and not options.get("rdeps")
                    and options.get("url")):
                # A package built from a subdirectory of a shared repository
                # (``source``) keeps its control file under that subdirectory,
                # not at the repository root (e.g. simaai-heap builds from
                # heap_manager/ in the simaai-soc-pipeline repo).
                source = options.get("source")
                control_path = (f"{source}/debian/control" if source
                                else "debian/control")
                text = fetch_control(options.get("url"),
                                     options.get("branch", "master"),
                                     options.get("commit-id"),
                                     control_path)
                if text:
                    # Honour the build profiles the manifest selects (e.g.
                    # DEB_BUILD_PROFILES=pkg.simaai-trace.lib), so a profile-split
                    # source derives only the deps that profile builds rather
                    # than the union across profiles (which would reintroduce
                    # the build cycle the profiles break).
                    profiles = set()
                    for entry in options.get("env_extra", []) or []:
                        if isinstance(entry, str) and entry.startswith("DEB_BUILD_PROFILES="):
                            profiles.update(entry.split("=", 1)[1].replace(",", " ").split())
                    parsed = parse_control(text, profiles)
                    # Build-Depends keep the arch/version qualifiers from control
                    # (target libs are ':arm64', native tools are bare); runtime
                    # Depends are bare names that PopDeps qualifies with the arch.
                    self.control_produced[name] = parsed["produced"]
                    if parsed["produced"]:
                        producer_debs[name] = list(parsed["produced"])
                    OmegaConf.set_struct(options, False)
                    options["bdeps"] = parsed["build_depends"]
                    options["rdeps"] = parsed["run_depends"]
                    logging.info(
                        f"{name}: derived dependencies from debian/control - "
                        f"bdeps={parsed['build_depends']}, "
                        f"rdeps={parsed['run_depends']}, "
                        f"produces={parsed['produced']}")
            # Follow this package's dependency edges to the rest of the
            # closure. The build graph orders a package after the runtime
            # closure of its build deps, so every build dep's rdeps must have
            # their control fetched too; following both bdeps and rdeps reaches
            # all controls the graph needs.
            for dep in (list(options.get("bdeps", []) or [])
                        + list(options.get("rdeps", []) or [])):
                producer = producer_of(dep)
                if producer and producer not in visited:
                    queue.append(producer)

    def build_dependency_graph(self) -> dict:
        """API to parse the package list from multiple yaml files and
        generate a dependency graph

        :param self: A self reference
        :return: A key:value pair of pkg to dependencies
        :rtype: Dictionary
        """
        # Map every package to the .deb names it produces. A package with no
        # debfiles field emits the default trio (<name>, <name>-dev,
        # <name>-dbgsym); otherwise it emits exactly what debfiles lists. The
        # ${platform} interpolation is already resolved by OmegaConf here.
        deb_producers = {}
        for pkg_name, config in self.packages.items():
            debfiles = config["options"].get("debfiles")
            if isinstance(debfiles, str):
                # A string would be iterated character-by-character here and
                # in the builder's allowed-package filter, which then silently
                # deletes every built .deb at publish time. Refuse it up
                # front: debfiles is a list of package-name tokens (or absent
                # for the default <name>/-dev/-dbgsym trio).
                logging.error(
                    f"{pkg_name}: debfiles must be a list of package-name "
                    f"tokens, got the string {debfiles!r}")
                sys.exit(1)
            produced = self.control_produced.get(pkg_name)
            if debfiles:
                deb_producers[pkg_name] = list(debfiles)
            elif produced:
                # Exact binary set from debian/control; more accurate than the
                # default trio (it captures extra binaries such as a daemon
                # package, and omits a -dev/-dbgsym the source never builds).
                deb_producers[pkg_name] = list(produced)
            else:
                deb_producers[pkg_name] = [pkg_name, f"{pkg_name}-dev",
                                           f"{pkg_name}-dbgsym"]
        # Kept for the mirror import: --fetch-deps imports dependency
        # producers by config name, and the debfiles tokens are the fallback
        # when the mirror's Source field differs (e.g. the kernel).
        self.deb_producers = deb_producers
        # Every .deb the manifest builds, so the deps task can tell a target
        # dep that lost its '# Target deps' marker from a missing host tool.
        self.state.manifest_debs = {tok for debs in deb_producers.values()
                                    for tok in debs}

        # Dependencies are .deb names; resolve each to the package that builds
        # it. External apt packages resolve to nothing and drop out.
        def producers(dep_names):
            out = []
            for dep in dep_names:
                producer = self._find_deb_producer(dep.split(":")[0],
                                                   deb_producers)
                if producer and producer not in out:
                    out.append(producer)
            return out

        bdep_producers = {}
        rdep_producers = {}
        for pkg_name, config in self.packages.items():
            opts = config["options"]
            bdep_producers[pkg_name] = producers(opts.get("bdeps", []) or [])
            rdep_producers[pkg_name] = producers(opts.get("rdeps", []) or [])

        # Build order is driven by build dependencies: a package must be built
        # after its build deps and after the runtime closure of those build
        # deps. The build sysroot is not just the build deps -- PopDeps.add_deps
        # expands each build dep's runtime Depends (a -dev package needs its
        # runtime .so present to link), and those runtime deps are locally built
        # packages that must exist first. A package's *own* runtime deps are not
        # build inputs and create no edge here; they are recorded in the
        # produced .deb's Depends and resolved at image-assembly time.
        graph = {}
        for pkg_name in self.packages:
            required = []
            frontier = list(bdep_producers[pkg_name])
            while frontier:
                dep = frontier.pop()
                if dep == pkg_name or dep in required:
                    continue
                required.append(dep)
                # dep lands in pkg_name's sysroot, so its runtime deps do too.
                frontier.extend(rdep_producers.get(dep, []))
            graph[pkg_name] = required

        # A dry run leaves the workspace untouched, so the .gv files of the
        # last real build stay as they are.
        if not self.state.dry_run:
            export_graphviz_deps(graph, self.state.workspace)
        return graph

    def _find_deb_producer(self, deb: str, deb_producers: dict) -> str | None:
        """Return the package that builds the given .deb name, or None if no
        package in the build produces it. A debfiles token matches the .deb
        name either exactly or as a dash-separated prefix (so 'linux-image'
        covers 'linux-image-6.18.3-modalix'), mirroring the builder's filter.
        """
        for pkg_name, debs in deb_producers.items():
            for token in debs:
                if deb == token or deb.startswith(token + "-"):
                    return pkg_name

        return None

    def topological_sort(self, build_order):
        """Helper API to topological sort the packages and create a build order
        """
        in_degree = {pkg: 0 for pkg in build_order}
        adjacency_list = {pkg: [] for pkg in build_order}

        for pkg, deps in build_order.items():
            for dep in deps:
                if dep not in in_degree:
                    in_degree[dep] = 0
                in_degree[pkg] += 1
                if dep in adjacency_list:
                    adjacency_list[dep].append(pkg)

        queue = deque([pkg for pkg in in_degree if in_degree[pkg] == 0])
        sorted_order = []

        while queue:
            pkg = queue.popleft()
            sorted_order.append(pkg)

            for dependent in adjacency_list.get(pkg, []):
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    queue.append(dependent)

        if len(sorted_order) != len(in_degree):
            raise ValueError("Circular dependency detected!")

        return sorted_order

    def package_config_load(self, packages:List) -> dict:
        """Helper API to load yaml config for individual packages

        :param packages: A list of packages for whom the yamls are to be loaded
        :return: Dictionary of package yamls
        :rtype: Dictionary
        """
        pkgs = {}
        for package in packages:
            name = package
            # TODO: Auto resolve paths
            config = {}
            try :
                config = package
                self.package_configs[config["options"].get("name")] = package
            except Exception as e:
                logging.error(f"Failed to read config file : {e}")
                # TODO Check for duplicate packages
            pkgs[config["options"].get("name")] = config
        return pkgs

    def dry_run_tasks(self, pkg) -> list:
        """Tasks a real run would execute for `pkg`, read from its
        done-markers without removing any of them. A rebuild wipes the
        package folder first, so nothing counts as done there."""
        donedir = (None if self.rebuild_requested
                   else self.donedir.joinpath(pkg, "tmp/done"))
        return plan_order(self.state.tasks, donedir)[0]

    def report_dry_run(self) -> None:
        """Report what a real run would do and change nothing. The apt
        sources, the mirror import and every build task are skipped."""
        if self.build_order:
            listing = "\n".join(
                f"  {i}. {pkg}: "
                f"{', '.join(self.dry_run_tasks(pkg)) or 'nothing to do'}"
                for i, pkg in enumerate(self.build_order, 1))
            logging.info(f"Dry run: {len(self.build_order)} package(s) in "
                         f"build order, with the tasks each would run:\n"
                         f"{listing}")
        else:
            logging.info("Dry run: no package would be built")
        if self.import_names and self.will_build:
            logging.info(f"Dry run: would import "
                         f"{len(self.import_names)} package(s) from the daily "
                         f"mirror: {sorted(self.import_names)}")

    def run(self):
        """Run callback from the backend interface
        """
        if self.state.dry_run:
            self.report_dry_run()
            return

        codename = self.stage.get("codename")
        default_key = "/etc/apt/trusted.gpg.d/simaai.gpg"
        if not os.path.exists(default_key):
            default_key = "/usr/share/keyrings/custom-repo.gpg"
        key_path = os.environ.get("KEY_PATH", default_key)
        pull = os.environ.get("REPO_PULL")
        if pull:
            repos = [r.strip() for r in pull.split(",") if r.strip()]
        else:
            repos = [os.environ.get("REPO", "http://localhost") + "/deb/" + os.environ.get("BUILD_TYPE", "custom")]
        if self.state.fetch_deps:
            # Imported debs carry their real runtime Depends, which can name
            # SiMa packages outside the config-level graph closure (runtime
            # cycles like socpipeline <-> appcomplex are legal for dpkg but
            # deliberately absent from the yaml rdeps). Serve those straight
            # from the daily mirror so a no-env fetch-deps build resolves the
            # full transitive closure via apt.
            daily = mirror.mirror_url()
            if daily not in repos:
                repos.append(daily)

        with open("/etc/apt/sources.list.d/simaai.list", "r+") as list:
            lines = list.readlines()

            template = next((l for l in lines if "#simaai repo" in l), None)
            if template is None:
                raise Exception("No '#simaai repo' template line in simaai.list")
            kept = [l for l in lines if "#simaai repo" not in l]
            new_simaai = []
            for url in repos:
                parts = {
                    "pkg": "deb",
                    "key": '[signed-by=/usr/share/keyrings/custom-repo.gpg]' if "localhost" in url else f"[signed-by={key_path}]",
                    "url": url,
                    "codename": codename,
                    "license": "non-free",
                    "comment": "#simaai repo",
                }

                new_simaai.append(f"{parts['pkg']} {parts['key']} {parts['url']} {parts['codename']} {parts['license']} {parts['comment']}\n")
            new_content = kept + new_simaai

            if new_content != lines:
                logging.info(f"Updating simaai.list: SiMa repos {repos}, lines: {new_content}")
                list.seek(0)
                list.writelines(new_content)
                list.truncate()

                utils.apt_update()

        if self.import_names and self.will_build:
            logging.info("Importing unselected rare/opensource packages "
                         "missing from the local repository")
            try:
                imported = mirror.import_missing(self.import_names, codename,
                                                 producers=self.deb_producers)
            except RuntimeError as exc:
                logging.error(f"Mirror import failed: {exc}")
                sys.exit(1)
            if imported:
                utils.apt_update()

        progress.start(len(self.build_order))
        try:
            for pkg_name in self.build_order:
                logging.info(f"Building {pkg_name}")
                progress.package_started(pkg_name)
                self.rucksack_backend(self.package_configs[pkg_name])
                progress.package_done()
        finally:
            progress.stop()

    def rucksack_backend(self, pkg_yaml_cfg: str) -> bool:
        """ Helper API that, given a package config, builds it by dispatching to
        the appropriate build module.
        :param pkg_yaml_cfg: This is the package config file for individual package
                             building
        :raises: [RuntimeError] on fail to execute the build
        """
        config = pkg_yaml_cfg
        logging.info(f"Running {config.name}")
        try:
            module_cls = get_module(config.module)
            module = module_cls(self.state, config, config.get("options"))
            module.run()
        except RuntimeError as exc:
            logging.exception(f"Failed to load module {config.name}: {exc}")
            sys.exit(1)
