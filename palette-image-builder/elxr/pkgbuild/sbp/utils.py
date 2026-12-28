"""
Copyright (c) 2024-2025 Wind River Systems, Inc.
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Process/command helpers and the OmegaConf resolvers used by package manifests.
run_command, fetch, which and format_command come from Wind River's pasha
(``pasha/utils.py``); package_constructor and the ``loopdev``/``package``/
``concat`` resolvers come from SiMa.ai's additions to that file. Changed by
SiMa.ai: run_command decodes output with errors="replace", the resolvers are
registered with replace=True, package_constructor logs at debug level, and
redirect_fds, apt_update and sudo_cmd are new.
"""

import contextlib
import logging
import time
import os
import shutil
import subprocess
import sys
from urllib.parse import urlparse

from omegaconf import OmegaConf

LOG = logging.getLogger(__name__)


@contextlib.contextmanager
def redirect_fds(logpath):
    """Temporarily point the process stdout/stderr file descriptors at
    `logpath`. Captures the output of libraries that spawn child processes
    writing straight to the inherited descriptors (apt/dpkg), which would
    bypass logging and garble the live progress display."""
    sys.stdout.flush()
    sys.stderr.flush()
    saved_out = os.dup(1)
    saved_err = os.dup(2)
    fd = os.open(logpath, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.dup2(fd, 1)
        os.dup2(fd, 2)
        yield
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(saved_out, 1)
        os.dup2(saved_err, 2)
        os.close(fd)
        os.close(saved_out)
        os.close(saved_err)


# apt-get update errors that a concurrent reprepro re-export produces.
APT_EXPORT_RACE_MARKERS = ("Hash Sum mismatch", "File has unexpected size")


def apt_update(log=logging, attempts=5, delay=15):
    """apt-get update with retries for shared-repo re-export races.

    A concurrent publisher re-exporting a reprepro repo between apt
    fetching InRelease and the index files fails one update with a
    size/hash mismatch; the identical rerun passes. Any other failure
    (403/404, missing Release file) is permanent and raises at once.
    Raises with apt's output when all attempts fail.
    """
    for attempt in range(1, attempts + 1):
        ret, out = run_command(sudo_cmd(["apt-get", "update"]))
        if not ret:
            return
        race = any(m in out for m in APT_EXPORT_RACE_MARKERS)
        if not race or attempt == attempts:
            raise Exception(f"Doing apt update failed:\n{out}")
        log.warning(f"apt update failed (attempt {attempt}/{attempts}), "
                    f"repo may be mid-export; retrying in {delay}s")
        time.sleep(delay)


def sudo_cmd(args):
    """Prefix a command with sudo unless we already are root, so apt and
    reprepro work in both the root-only CI images and developer containers."""
    if os.geteuid() == 0:
        return list(args)
    # -n: never prompt. A password prompt would block a CI build forever;
    # failing loudly on a missing NOPASSWD rule is the better outcome.
    return ["sudo", "-n"] + list(args)


def run_command(args, **kwargs):
    """Run a command in a shell."""
    LOG.debug("Running %s" % format_command(args))

    outputs = ""
    try:
        sp = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.PIPE,
            universal_newlines=True,
            # Interleaved parallel-make output can split a UTF-8 sequence; don't abort on it.
            errors="replace",
            **kwargs,
        )
    except FileNotFoundError:
        msg = f"You do not have {args[0]} installed."
        LOG.error(msg)
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        args = format_command(args)
        msg = (
            f"Running the following command {args} resulted in a non-zero return code: "
        )
        msg += f"{e.returncode}"
        LOG.error(msg)
        LOG.error("'stdout': ")
        LOG.error(e.stdout)
        LOG.error("'stderr': ")
        LOG.error(e.stderr)
        sys.exit(1)
    except Exception as e:
        msg = f"Error running the following command {format_command(args)}: {e}"
        LOG.error(msg)
        sys.exit(1)

    while True:
        output = sp.stdout.readline()
        if output:
            LOG.debug(output.rstrip("\n"))
            outputs += output
        if sp.poll() is not None:
            break

    # Read the remaining logs from stdout after process terminates
    ret = sp.poll()
    output = sp.stdout.read()
    if output:
        LOG.debug(output.rstrip("\n"))
        outputs += output

    return ret, outputs.rstrip("\n")


def fetch(source):
    """Fetch a file from a specific site."""
    a = urlparse(source)
    path = os.path.basename(a.path)

    LOG.info(f"Fetching from {source}.")
    run_command(["curl", source, "-o", path])
    return path


def which(cmd):
    return shutil.which(cmd)


def format_command(args):
    """Format command string for pretty printing."""
    if isinstance(args, list):
        return subprocess.list2cmdline(args)


def package_constructor(filename, params=None):
    try:
        LOG.debug(f"Loading package {filename}, parmas: {params}")
        if params:
            paramsconf = OmegaConf.create(params)
        else:
            paramsconf = OmegaConf.create()
        return OmegaConf.merge(paramsconf, OmegaConf.load(filename))
    except Exception as e:
        LOG.exception(f"Failed to read package file: {e}")
        sys.exit(1)


def set_logger(logger):
    global LOG
    LOG = logger


def get_loop_device():
    if not hasattr(get_loop_device, "loopdev"):
        get_loop_device.loopdev = os.popen('losetup -f').read().strip()

    return get_loop_device.loopdev


OmegaConf.register_new_resolver("loopdev", get_loop_device, replace=True)
OmegaConf.register_new_resolver("package", package_constructor, replace=True)
OmegaConf.register_new_resolver("concat", lambda a, b: a + b, replace=True)
