"""
Copyright (c) 2026 SiMa.ai Technologies, Inc.

SPDX-License-Identifier: Apache-2.0

Derive a package's dependencies from its ``debian/control`` instead of the
manifest. Packages whose YAML manifest declares neither ``bdeps`` nor ``rdeps``
carry their dependency information only in the ``debian/control`` shipped in the
source repository. Rather than clone the whole repository to read that one
file, ``fetch_control`` performs a blobless partial fetch (only the commit and
tree objects are transferred) and then pulls the single control blob on demand,
reusing the SSH credentials the full clone already relies on.

``parse_control`` turns the control text into the source's build dependencies,
the runtime dependencies of every binary package and the set of binary packages
the source produces. The control file is the single source of truth. Because
the build cross-compiles for the target, ``Build-Depends`` are split into native
build tools (run on the build host) and cross-compiled target libraries; the
split is expressed with column-0 comment markers in the control file::

    Build-Depends:
    # Host deps
     debhelper-compat (= 13),
     cmake,
     pkg-config,
    # Target deps
     liblttng-ust-dev,
     swsoc-video-codec-modalix-dev,

Everything under a ``# Host deps`` marker (and anything before the first marker)
is native and kept bare; everything under a ``# Target deps`` marker is a target
dependency and is qualified with the target architecture (``:arm64``). No
package names are hard-coded here, and no architecture qualifier is required in
the control file -- the section markers are authoritative, so any ``:arch``
still written on an entry is ignored. Runtime ``Depends`` are always for the
target and are returned as bare names (the package task qualifies them).
"""

import logging
import re
import tempfile

from sbp import utils

LOG = logging.getLogger(__name__)

# Target architecture cross-compiled Build-Depends are qualified with.
TARGET_ARCH = "arm64"

# name[:arch] optionally followed by a "(op version)" constraint.
_DEP_RE = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9+.-]*)"          # package name
    r"(?::[A-Za-z0-9][A-Za-z0-9-]*)?"         # optional (ignored) :arch qualifier
    r"(?:\s*\(\s*([<>=]+)\s*([^)]+?)\s*\))?"  # optional (op version)
)


def fetch_control(url, branch, commit=None, path="debian/control"):
    """Return the ``debian/control`` text of a remote git repository without
    cloning it, or ``None`` when the repository has no control file at ``path``
    or cannot be reached.

    ``path`` is the control file's location within the repository; it defaults
    to the repository root ``debian/control`` but is set to
    ``<source>/debian/control`` for a package built from a subdirectory of a
    shared repository (e.g. simaai-heap in the simaai-soc-pipeline repo).

    Only the branch tip is consulted; a pinned ``commit`` is used as the fetch
    ref when the remote allows it, otherwise the branch is fetched (control
    rarely differs between the tip and a pinned commit)."""
    ref = commit or branch
    with tempfile.TemporaryDirectory(prefix="sbp_control_") as tmp:
        setup = [
            ["git", "-C", tmp, "init", "-q"],
            ["git", "-C", tmp, "remote", "add", "origin", url],
        ]
        for cmd in setup:
            if utils.run_command(cmd)[0]:
                LOG.warning(f"Can't initialise a scratch repo for {url}")
                return None
        # Prefer the pinned commit, falling back to the branch: not every
        # remote allows fetching an arbitrary SHA by want.
        fetched = False
        for want in ([commit, branch] if commit else [branch]):
            if not want:
                continue
            cmd = ["git", "-C", tmp, "fetch", "-q", "--depth", "1",
                   "--filter=blob:none", "origin", want]
            if utils.run_command(cmd)[0] == 0:
                fetched = True
                break
        if not fetched:
            LOG.warning(f"Can't fetch control metadata for {url}@{ref}")
            return None
        status, out = utils.run_command(
            ["git", "-C", tmp, "cat-file", "-p", f"FETCH_HEAD:{path}"])
        if status:
            LOG.info(f"No {path} in {url}@{ref}")
            return None
        return out


def _parse_fields(stanza):
    """Fold a control stanza into a ``field -> value`` mapping, joining the
    RFC-822 continuation lines (those indented with a space or tab) and ignoring
    column-0 comment lines."""
    fields = {}
    key = None
    for line in stanza.splitlines():
        if not line.strip():
            continue
        if line.lstrip().startswith("#"):
            continue
        if line[0] in " \t":
            if key is not None:
                fields[key] += " " + line.strip()
        elif ":" in line:
            key, _, value = line.partition(":")
            key = key.strip()
            fields[key] = value.strip()
        else:
            key = None
    return fields


def _profiles_satisfied(groups, active):
    """Evaluate a build-profile restriction against the active profile set.

    ``groups`` are the contents of each ``<...>`` restriction formula attached
    to a dependency (or a package's ``Build-Profiles`` field). A dependency is
    active if any formula holds (OR across formulas); within a formula every
    term must hold (AND); a ``!name`` term negates. No formulas means the
    dependency is unconditionally active."""
    if not groups:
        return True
    for g in groups:
        terms = g.split()
        if terms and all((t[1:] not in active) if t.startswith("!")
                         else (t in active) for t in terms):
            return True
    return False


def _build_dep_token(part, mode, profiles):
    """Normalise one Build-Depends atom to a token, or ``None`` to drop it.

    Entries whose ``<build profile>`` restriction is not satisfied by the
    active ``profiles`` are dropped (this is what breaks the build cycles the
    profiles exist for). ``mode`` is ``"target"`` under a target-deps section
    and ``"host"`` (or ``None``) otherwise. A target dependency is qualified
    with the target architecture and keeps an exact version pin; a host
    dependency stays a bare native name. Any ``:arch`` written on the entry is
    ignored -- the section marker decides the architecture."""
    part = part.split("|", 1)[0]                  # first alternative
    if not _profiles_satisfied(re.findall(r"<([^>]*)>", part), profiles):
        return None                               # inactive under these profiles
    part = re.sub(r"<[^>]*>", "", part)           # drop <build profiles>
    part = re.sub(r"\[[^\]]*\]", "", part)        # drop [arch restrictions]
    part = part.strip()
    if not part or part.startswith("$"):          # substitution variable
        return None
    m = _DEP_RE.match(part)
    if not m:
        return None
    name, op, ver = m.group(1), m.group(2), m.group(3)
    if mode != "target":
        return name
    token = f"{name}:{TARGET_ARCH}"
    if op == "=" and ver and not ver.strip().startswith("$"):
        token += "=" + ver.strip()
    return token


def _parse_build_depends(stanza, profiles):
    """Parse a source stanza's ``Build-Depends``/``Build-Depends-Indep`` into
    architecture-tagged tokens, driven by the ``# Host deps`` / ``# Target deps``
    section comments (see the module docstring) and filtered by the active
    build ``profiles``."""
    out = []
    mode = None            # None/"host" -> native, "target" -> target arch
    collecting = False
    for line in stanza.splitlines():
        is_indented = line[:1] in " \t"
        is_comment = line.lstrip().startswith("#")
        if not is_indented and not is_comment:
            header = re.match(r"([A-Za-z0-9][A-Za-z0-9-]*):(.*)$", line)
            if header:
                collecting = header.group(1) in ("Build-Depends",
                                                 "Build-Depends-Indep")
                if collecting:
                    mode = None
                    for part in header.group(2).split(","):
                        tok = _build_dep_token(part, mode, profiles)
                        if tok and tok not in out:
                            out.append(tok)
                continue
        if not collecting:
            continue
        if is_comment:
            low = line.lower()
            if "host" in low:
                mode = "host"
            elif "target" in low:
                mode = "target"
            continue
        for part in line.split(","):
            tok = _build_dep_token(part, mode, profiles)
            if tok and tok not in out:
                out.append(tok)
    return out


def _bare_deps(*field_values):
    """Bare package names from one or more dependency field values (runtime
    deps): first alternative only, profiles/arch restrictions and substitution
    variables dropped, version and arch stripped."""
    out = []
    for value in field_values:
        for part in value.split(","):
            part = part.split("|", 1)[0]
            part = re.sub(r"<[^>]*>", "", part)
            part = re.sub(r"\[[^\]]*\]", "", part)
            part = part.strip()
            if not part or part.startswith("$"):
                continue
            m = _DEP_RE.match(part)
            if m and m.group(1) not in out:
                out.append(m.group(1))
    return out


def _bare(token):
    """Bare package name of a dependency token (``foo:arm64=1.2`` -> ``foo``)."""
    return token.split(":", 1)[0].split("=", 1)[0]


def parse_control(text, profiles=None):
    """Parse ``debian/control`` text into ``build_depends`` (the source's
    Build-Depends, target entries tagged with the target arch per the section
    markers), ``run_depends`` (the union of every binary package's runtime
    dependencies, as bare names) and ``produced`` (the binary package names the
    source builds). Dependencies on binaries the source produces itself are
    dropped.

    ``profiles`` is the set of active ``DEB_BUILD_PROFILES`` for the build.
    Build-Depends gated by an unsatisfied ``<profile>`` are dropped, and binary
    packages whose ``Build-Profiles`` are not satisfied are excluded from both
    ``produced`` and ``run_depends`` -- so a profile-split source (e.g.
    simaai-trace built with pkg.simaai-trace.lib) derives only the deps and
    binaries that profile actually builds, instead of the union across
    profiles."""
    profiles = set(profiles or ())
    build_depends = []
    run_depends = []
    produced = []
    source_done = False
    for stanza in re.split(r"\n[ \t]*\n", text.strip()):
        fields = _parse_fields(stanza)
        if "Source" in fields and not source_done:
            source_done = True
            build_depends = _parse_build_depends(stanza, profiles)
        if "Package" in fields:
            if not _profiles_satisfied(
                    re.findall(r"<([^>]*)>", fields.get("Build-Profiles", "")),
                    profiles):
                continue          # this binary is not built under these profiles
            name = fields["Package"].strip()
            if name and name not in produced:
                produced.append(name)
            for dep in _bare_deps(fields.get("Pre-Depends", ""),
                                  fields.get("Depends", "")):
                if dep not in run_depends:
                    run_depends.append(dep)

    produced_set = set(produced)
    build_depends = [d for d in build_depends if _bare(d) not in produced_set]
    run_depends = [d for d in run_depends if d not in produced_set]
    return {
        "build_depends": build_depends,
        "run_depends": run_depends,
        "produced": produced,
    }
