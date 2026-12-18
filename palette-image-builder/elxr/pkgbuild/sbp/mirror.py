"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Import prebuilt .debs from the daily mirror into the local reprepro
repository. Used for the rare/opensource package groups when they are not
selected for a local build: instead of building them, their packages are
fetched from the mirror so the package and image builds still find every
package in the local repository.
"""

import logging
import os
import re
import ssl
import subprocess
import tempfile
import urllib.request

from sbp import utils

LOG = logging.getLogger(__name__)

ARCHITECTURES = ("arm64", "i386", "amd64")
COMPONENT = "non-free"

try:
    import apt_pkg

    apt_pkg.init_system()

    def _newer(a, b):
        """True when Debian version a is newer than b."""
        return apt_pkg.version_compare(a, b) > 0

except ImportError:

    def _newer(a, b):
        """Fallback 'sort -V'-style comparison when python3-apt is absent."""
        key = lambda v: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", v)]
        return key(a) > key(b)


def mirror_url():
    """The apt repository that packages of unselected groups are imported from (sbp import,
    sbp package without -g all, --fetch-deps). There is no default."""
    url = os.environ.get("DAILY_MIRROR", "")
    if not url:
        raise RuntimeError("DAILY_MIRROR is not set: name the apt repository to import packages "
                           "from, or build every group with sbp package -g all")
    return url


def local_repo_basedir():
    """Local reprepro repository, matching where the package task publishes."""
    root = os.environ.get("REPO_ROOT", "/var/www/html/deb/")
    return root + os.environ.get("BUILD_TYPE", "custom")


def _fetch(url):
    # https is verified against the system CA bundle. SBP_MIRROR_INSECURE=1 accepts a mirror
    # whose certificate the bundle lacks (an in-house CA), at the cost of authenticity.
    insecure = (url.startswith("https") and
                os.environ.get("SBP_MIRROR_INSECURE", "").lower() in ("1", "true", "yes"))
    context = ssl._create_unverified_context() if insecure else None
    return urllib.request.urlopen(url, timeout=60, context=context)


def fetch_index(codename):
    """Parse the mirror's Packages indices and return ``(index, sources)``.

    ``index`` maps binary package name -> (version, pool path) of the newest
    version the mirror carries for any architecture. ``sources`` maps a source
    package name -> the set of every binary package built from it (e.g.
    ``tvm`` -> ``{tvm, tvm-dev, python3-tvm, tvm-dbgsym}``). A binary whose
    stanza omits the ``Source`` field is its own source, so it also appears in
    ``sources`` keyed by its own name."""
    base = mirror_url()
    index = {}
    sources = {}
    reachable = False
    errors = []
    for arch in ARCHITECTURES:
        url = f"{base}/dists/{codename}/{COMPONENT}/binary-{arch}/Packages"
        try:
            with _fetch(url) as resp:
                text = resp.read().decode("utf-8", "replace")
            reachable = True
        except Exception as e:
            LOG.debug(f"No package index at {url}: {e}")
            errors.append(e)
            continue
        for stanza in text.split("\n\n"):
            fields = dict(line.split(": ", 1) for line in stanza.splitlines()
                          if ": " in line and not line.startswith(" "))
            name = fields.get("Package")
            version = fields.get("Version")
            filename = fields.get("Filename")
            if not (name and version and filename):
                continue
            # "Source" may carry a version in parentheses (e.g. "tvm (1.4.1)")
            # and is absent when the binary name equals the source name.
            source = fields.get("Source", name).split(" ", 1)[0]
            sources.setdefault(source, set()).add(name)
            if name not in index or _newer(version, index[name][0]):
                index[name] = (version, filename)
    if not reachable:
        cause = f" ({errors[-1]})" if errors else ""
        if any(isinstance(getattr(e, "reason", e), ssl.SSLCertVerificationError) for e in errors):
            cause += ("; the mirror's certificate is not trusted: add its CA to the system "
                      "bundle, or set SBP_MIRROR_INSECURE=1 to accept it")
        raise RuntimeError(
            f"No package indices reachable at {base}/dists/{codename}{cause}")
    return index, sources


def _reprepro(basedir, args):
    # Even read-only queries (listmatched) create a lock file in the repo's
    # db/ directory, so every call needs write access to root-owned /var/www.
    cmd = utils.sudo_cmd(["reprepro", "-b", basedir, "-C", COMPONENT] + args)
    LOG.debug(f"Running {' '.join(cmd)}")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode, proc.stdout + proc.stderr


def local_packages(basedir, codename):
    """Names of the packages present in the local repository."""
    ret, output = _reprepro(basedir, ["listmatched", codename, "*"])
    if ret:
        raise RuntimeError(f"Can't list the local repository {basedir}: {output}")
    names = set()
    for line in output.splitlines():
        # "<codename>|<component>|<arch>: <name> <version>"
        if ": " in line:
            names.add(line.split(": ", 1)[1].split()[0])
    return names


def import_missing(names, codename, force=False, producers=None):
    """Make sure every package in names is present in the local repository,
    importing the missing ones from the daily mirror.

    ``names`` are source/config package names. A single source can build
    several binary packages (``tvm`` -> ``tvm``, ``tvm-dev``, ``python3-tvm``),
    and a local build that build-depends on one of the extra binaries (e.g. a
    ``-dev`` package) needs it in the local repository too. So each name is
    expanded to every binary the mirror builds from that source, and presence
    is checked per binary: a source whose runtime package is already local no
    longer masks its still-missing ``-dev`` sibling. ``-dbgsym`` binaries are
    skipped -- builds never need debug symbols and they only bloat the repo.

    ``producers`` optionally maps a config name to its ``debfiles`` tokens.
    It is the fallback for packages whose mirror source name differs from the
    config name (the kernel: config ``linux-modalix``, mirror ``Source:
    linux-upstream``): a name absent from the mirror's source map is expanded
    to the mirror binaries matching its tokens, exactly or as a
    dash-separated prefix (``linux-image`` covers
    ``linux-image-6.18.3-modalix``), mirroring the builder's debfiles filter.

    Binaries the local repository already carries are left untouched (a
    locally built version wins over the mirror's) unless ``force`` is set, in
    which case they are re-imported from the mirror (the mirror's version
    replaces the local one; an identical version is a no-op). Returns the
    list of binary packages actually added/updated; raises RuntimeError when a
    source is available in neither place or an import fails.
    """
    basedir = local_repo_basedir()
    present = local_packages(basedir, codename)
    index, sources = fetch_index(codename)

    producers = producers or {}

    def binaries_for(name):
        if name in sources:
            return sources[name]
        tokens = producers.get(name) or ()
        return {b for b in index
                if any(b == t or b.startswith(f"{t}-") for t in tokens)}

    resolved = {n: binaries_for(n) for n in names}

    # A source absent from the mirror is fatal only when we don't already have
    # it locally; a source we can't refresh from the mirror keeps its local copy.
    absent = [n for n in names if not resolved[n]]
    blocking = [n for n in absent if n not in present]
    if blocking:
        raise RuntimeError(
            f"Not in the local repository and not on the mirror "
            f"{mirror_url()}: {', '.join(sorted(blocking))}. Build the packages "
            f"locally (sbp package -g ...) or publish them to the mirror.")
    for n in absent:
        LOG.info(f"{n} is not on the mirror; keeping the local copy")

    # Expand each source to its binary packages (dropping debug symbols).
    binaries = sorted({
        b for n in names for b in resolved[n]
        if not b.endswith("-dbgsym")
    })
    if force:
        wanted = binaries
        skipped = []
    else:
        skipped = [b for b in binaries if b in present]
        wanted = [b for b in binaries if b not in present]
    if skipped:
        LOG.info(f"Already in the local repository: "
                 f"[ {', '.join(repr(n) for n in skipped)}]")
    if not wanted:
        return []

    base = mirror_url()
    imported = []
    with tempfile.TemporaryDirectory(prefix="sbp_mirror_") as tmpdir:
        for name in wanted:
            version, filename = index[name]
            url = f"{base}/{filename}"
            deb = os.path.join(tmpdir, os.path.basename(filename))
            LOG.info(f"Importing {name} {version} from {url}")
            try:
                with _fetch(url) as resp, open(deb, "wb") as out:
                    out.write(resp.read())
            except Exception as e:
                raise RuntimeError(f"Failed to download {url}: {e}")
            ret, output = _reprepro(basedir, ["includedeb", codename, deb])
            if ret:
                raise RuntimeError(
                    f"Failed to add {os.path.basename(deb)} to {basedir}: {output}")
            # reprepro keeps one version per package: an identical version is
            # skipped (no change), a newer one replaces the local copy.
            if "Skipping inclusion" in output:
                LOG.info(f"{name} {version} already current in the local repository")
            else:
                imported.append(name)
    return imported
