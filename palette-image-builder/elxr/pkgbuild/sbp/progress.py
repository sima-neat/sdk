"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Live three-row build progress display: a global task bar across the whole
build set, a package counter and the currently running task with its own
elapsed timer. Renders through the shared rich Console from ``sbp.log``,
so log records keep printing above the live rows.
"""

import contextlib

from rich.console import Group
from rich.live import Live
from rich.progress import (BarColumn, MofNCompleteColumn, Progress,
                           SpinnerColumn, TaskProgressColumn, TextColumn,
                           TimeElapsedColumn)

from sbp.log import console


class BuildProgress:
    """Track PacMan's package loop and each Builder's task loop.

    All methods are no-ops while the display is not started, so Builder can
    report progress unconditionally; standalone module runs (no PacMan in
    flight) fall back to the plain status spinner.
    """

    def __init__(self):
        self._tasks = Progress(
            TextColumn("Tasks   "), BarColumn(),
            MofNCompleteColumn(), TaskProgressColumn(),
            TimeElapsedColumn(), console=console)
        self._packages = Progress(
            TextColumn("Packages"), BarColumn(),
            MofNCompleteColumn(), TextColumn("{task.description}"),
            console=console)
        self._task = Progress(
            SpinnerColumn(), TextColumn("{task.description} -"),
            TimeElapsedColumn(), console=console)
        self._live = Live(Group(self._tasks, self._packages, self._task),
                          console=console, transient=True)
        self._active = False
        self._tasks_id = None
        self._packages_id = None
        self._num_packages = 0

    def start(self, num_packages):
        """Start the live display for a build of `num_packages` packages."""
        self._num_packages = num_packages
        # The global task total is unknown until the first Builder computes
        # its task order; package_tasks() calibrates it then.
        self._tasks_id = self._tasks.add_task("", total=None)
        self._packages_id = self._packages.add_task("", total=num_packages)
        self._active = True
        self._live.start()

    def stop(self):
        if self._active:
            self._active = False
            self._live.stop()

    def package_started(self, pkgname):
        if self._active:
            self._packages.update(self._packages_id, description=pkgname)

    def package_done(self):
        if self._active:
            self._packages.advance(self._packages_id)

    def package_tasks(self, num_tasks):
        """Calibrate the global task total from the first package: every
        package runs the same task list, since the task selection comes
        from the shared command line arguments."""
        if self._active and self._tasks.tasks[0].total is None:
            self._tasks.update(self._tasks_id,
                               total=num_tasks * self._num_packages)

    @contextlib.contextmanager
    def running_task(self, pkgname, taskname):
        """Show `taskname` as the currently running task with an elapsed
        timer, and advance the global task bar when it finishes. Falls
        back to a plain status spinner when the display is not active."""
        if not self._active:
            with console.status(f"Running {taskname} for {pkgname}"):
                yield
            return
        task_id = self._task.add_task(f"{pkgname}: {taskname}")
        try:
            yield
        finally:
            self._task.remove_task(task_id)
            self._tasks.advance(self._tasks_id)

    def task_skipped(self):
        """Count an already-done task towards the global task bar."""
        if self._active:
            self._tasks.advance(self._tasks_id)

    @contextlib.contextmanager
    def scan(self, num_packages):
        """Transient progress bar for the rebuild-mode source scan, which
        runs a git fetch per package and takes a while on big manifests.
        Yields a step(pkgname) callable to report the package whose git
        state is checked next."""
        if self._active:
            # The build display is already running; don't fight over the
            # terminal with a second live region.
            yield lambda pkgname: None
            return
        bar = Progress(
            TextColumn("Checking"), BarColumn(),
            MofNCompleteColumn(), TimeElapsedColumn(),
            TextColumn("{task.description}"), console=console)
        task_id = bar.add_task("", total=num_packages)
        checking = [False]

        def step(pkgname):
            if checking[0]:
                bar.advance(task_id)
            checking[0] = True
            bar.update(task_id, description=pkgname)

        live = Live(bar, console=console, transient=True)
        live.start()
        try:
            yield step
        finally:
            if checking[0]:
                bar.advance(task_id)
            live.stop()


progress = BuildProgress()
