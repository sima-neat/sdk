"""
Copyright (c) 2024-2025 Wind River Systems, Inc.
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Logging setup and the ``die`` helper. ``die``/``complete_step``/``print_step``
are vendored from pasha's ``pasha/log.py``; ``setup_log`` reconstructs the
rucksack logging behavior (console + ``sbp.log`` file).
"""

import contextlib
import logging
import os
import sys

from rich.console import Console
from rich.logging import RichHandler

LOG_FILE = "sbp.log"

# Single shared Console for both the task status spinner and console
# logging. Routing log records through the same rich Console lets rich
# print them above the live spinner line instead of mangling it. The
# console writes to a private duplicate of stderr so that redirecting
# the process file descriptors (to capture raw output of apt/dpkg child
# processes) does not silence or garble the live display.
console = Console(file=os.fdopen(os.dup(sys.stderr.fileno()), "w"))


def setup_log(debug=False):
    """Configure root logging to the console and to ``sbp.log``.

    Mirrors the behavior previously provided by ``rucksack.log.setup_log``:
    INFO to the console (DEBUG when ``--debug`` is passed) and DEBUG to the
    log file in the current working directory.
    """
    level = logging.DEBUG if debug else logging.INFO

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    # Avoid duplicate handlers if called more than once.
    for handler in list(root.handlers):
        root.removeHandler(handler)

    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    rich_handler = RichHandler(console=console, show_path=False,
                               log_time_format="%Y-%m-%d %H:%M:%S")
    rich_handler.setLevel(level)
    rich_handler.setFormatter(logging.Formatter("%(name)s: %(message)s"))
    root.addHandler(rich_handler)

    try:
        file_handler = logging.FileHandler(LOG_FILE, mode="w")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
    except OSError:
        # Read-only working directory - console logging is enough.
        pass


@contextlib.contextmanager
def complete_step(text, text2=None):
    """Pass a message to the user when a step is happening and
    when it ends.
    """
    print_step(text + "...")
    args = []
    yield args
    if text2 is None:
        text2 = text + " complete"
    print_step(text2.format(*args) + ".")


def print_step(text):
    """Display some text to the logging subsystem."""
    logging.info(f"{text}")


def die(msg, hint=None):
    """Print a message to the user and terminate.
    Hint to the user why sbp is being terminated.
    """
    logging.error(msg)
    if hint:
        logging.info(hint)
    sys.exit(1)
