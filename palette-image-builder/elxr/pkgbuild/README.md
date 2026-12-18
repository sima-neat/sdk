# sbp — SiMa.ai Build Package

`sbp` is a standalone command-line tool that builds Debian (`.deb`) packages from SiMa.ai package
manifests and publishes them to a `reprepro` repository.

It is the separated, self-contained successor of the `package` command that previously lived as a
patch on top of the `rucksack` CLI (`rs package`; rucksack is Wind River's eLxr image builder). All
the package-building functionality — the dependency-graph resolution, the `fetch → patch → deps →
configure → build → install → package` task pipeline, `.deb` generation, version stamping and repo
upload — is preserved. Only the entry point changed: it is now `sbp` instead of `rs`.

## The packages in this repository

`configs/packages/packages.yaml`, the default manifest, holds the Modalix kernel and the two
out-of-tree kernel modules that SiMa.ai's palette images carry:

| Package | Group | Source |
|---------|-------|--------|
| `linux-modalix` (`linux-image-6.18.3-modalix`, `linux-headers-6.18.3-modalix`, `linux-libc-dev`) | `frequent` | [SiMa-ai/simaai-linux](https://github.com/SiMa-ai/simaai-linux) at the tip of `master`, no commit pinned: today the 3.0 release, with the FIT step (see `configs/packages/kernel/linux.yaml`) |
| `smifb-modalix` | `frequent` | [teddywlq/smifb4.0](https://github.com/teddywlq/smifb4.0) v4.6.0 |
| `lttng-modules-modalix` | `frequent` | [lttng-modules](https://git.lttng.org/lttng-modules.git) v2.14.7 |

All three are in the `frequent` group, the manifest's only one, so `sbp package` builds them
with or without `-g all` and imports nothing (`--fetch-deps` aside); the examples below pass
`-g all`, as `pib package` does.

The supported way to build these packages is `pib package` in the Palette SDK's Palette Image
Builder ([sima-neat/sdk](https://github.com/sima-neat/sdk), `palette-image-builder/`; its README's
"Building the kernel" section and `pib package --help` give the steps and options). Every `pib`
command runs in the PIB image, which provides everything that
[Running sbp from this repository](#running-sbp-from-this-repository) lists and carries the sbp
and package configs of the commit of this repository that the SDK pins; `PIB_PKGBUILD_SRC` names
a checkout of this repository to use instead (needed while the pinned commit carries none).
`pib package` builds the module packages from pinned sources and the kernel from the tip of the
branch in `configs/packages/kernel/linux.yaml` (`master` of SiMa.ai's simaai-linux) or the kernel you name,
signs the kernel's FIT with the workspace's key (`pib keys fit`) when the source makes one, as
today's `master` (SiMa.ai's 3.0) does, and puts the packages in the workspace's `custom-debs/`
for `pib sign-debs` and `pib build`.

## Usage

```
sbp package -g all -p <package_name> [-t <task_name>]
```

### Top-level option (`sbp`)

| Option | Description | Default |
|--------|-------------|---------|
| `--workspace DIR` | Workspace folder for all build artifacts. Also settable via the `SBP_WORKSPACE` env var (the flag takes precedence). | `/var/tmp/rucksack` |

### Options for `sbp package`

| Option | Description | Default |
|--------|-------------|---------|
| `-c, --config PATH` | Path to the package manifest. | `configs/packages/packages.yaml` |
| `-p, --packages TEXT` | Comma-separated packages to build (no spaces). Each entry is a **substring** of a package name (`lttng` → `lttng-modules-modalix`). Missing dependencies are added automatically. Suffix a name with `+` to also build everything that depends on it. | _(all)_ |
| `-t, --tasks TEXT` | Comma-separated tasks to force-run (`fetch`, `patch`, `deps`, `configure`, `build`, `install`, `package`, plus the on-demand tasks `printtasks`, `clean`, `buildclean`, `pull`, `rebuilddeviated`, `rebuildupdated`). Suffix with `+` to force that task **and** every subsequent build task (`configure+` ≡ `configure,build,install,package`). | _(normal build)_ |
| `-g, --group TEXT` | Comma-separated package groups to build (no spaces): `frequent` (SiMa.ai packages rebuilt on every run), `rare` (SiMa.ai packages that change rarely), `opensource` (pinned third-party packages), or `all`. A manifest defines each group in its own file; this repository's has only `packages-frequent.yaml`, so here the default and `-g all` select the same packages, and `-g rare` or `-g opensource` selects none. When `frequent` is selected without `rare`/`opensource` (the default), a manifest's unselected groups are **not built**: their `.deb`s are imported from `DAILY_MIRROR` into the local repository, so the package and image builds still find every package. A run without `frequent` imports nothing, and `-g all` builds everything and imports nothing. | `frequent` |
| `-l, --localdebs` | Also store the generated `.deb` files in the `debs/` folder of the workspace (handy for deploying a `.deb` straight to a board). | off |
| `--debug` | Enable verbose (DEBUG-level) logging. | off |
| `--fetch-deps` | Fetch dependencies from the daily mirror instead of building them from sources; needs `DAILY_MIRROR`. | off |
| `--ccache/--no-ccache` | Compile through ccache, so unchanged translation units come from the cache. The cache is the workspace's `ccache` folder unless `CCACHE_DIR` is set; `CCACHE_MAXSIZE` bounds it. `SBP_CCACHE=0` is the same as `--no-ccache`. | on |
| `--dry-run` | Report the packages the run would build, in build order, and the tasks each one would run, then stop — nothing is built, no package folder or done-marker is touched and nothing is imported from the mirror. See [Previewing a run](#previewing-a-run). | off |

### Examples

```bash
# The kernel ('linux' matches only linux-modalix in this manifest)
sbp package -g all -p linux

# The two module packages, from scratch (a kernel this workspace has not built is built first)
sbp package -g all -p smifb,lttng -t clean+

# Every package in the manifest (imports nothing)
sbp package -g all

# Re-run the kernel from the build task onwards
sbp package -g all -p linux -t build+

# Also keep local .deb copies in the workspace's debs/ folder
sbp package -g all -p smifb -l

# Preview a run: the packages in build order and the tasks each would run
sbp package -g all -p lttng --dry-run

# What the default build would do with each package (BUILD column)
sbp list

# Rebuild every package whose sources fell behind their branch, plus
# everything depending on them
sbp package -g all -t rebuildupdated
```

### Rebuild tasks

`-t rebuilddeviated` and `-t rebuildupdated` scan the checked-out sources of the selected groups
and rebuild the packages whose sources drifted — `rebuilddeviated` flags a source on the wrong
branch or out of sync with upstream, `rebuildupdated` flags one that is on the right branch but
behind it — together with everything that (transitively) depends on them. The flagged packages'
workspace folders are wiped so the normal pipeline re-fetches and rebuilds them in topological
order.

### Previewing a run

`--dry-run` resolves the whole run — the package selection, the dependency graph, the build
order and the task list of every package — and then stops without changing anything: no package
folder is cleaned, no `.done` marker is dropped, nothing is imported from the mirror and no task
runs. Everything the run needs to *read* still happens, so the rebuild tasks still `git fetch`
each checkout to tell a drifted source from an up-to-date one.

The task list per package is the one the real run would execute, resolved from `-t` and the
`.done` markers already in the workspace — so `-t build` on a fully built package shows just
`build`, while the same flag on a package that only got as far as `patch` shows `deps,
configure, build`. Packages a rebuild would wipe start from scratch and show the full pipeline.
In a new workspace, a module package pulls in the kernel whose headers it builds against:

```
$ sbp package -g all -p lttng --dry-run
Dry run: 2 package(s) in build order, with the tasks each would run:
  1. linux-modalix: fetch, patch, deps, configure, build, install, package
  2. lttng-modules-modalix: fetch, patch, deps, configure, build, install, package
```

### `sbp list`

`sbp list [-c manifest]` shows every package of the manifest as a table — `NAME`, `GROUP`,
`BUILD`, `STATUS`, `VERSION` (from the manifest) and `BRANCH` (source branch) — without
building anything, followed by a summary line:

```
$ sbp list
NAME                   GROUP     BUILD  STATUS  VERSION  BRANCH
linux-modalix          frequent  local  -       -        master
smifb-modalix          frequent  local  -       -        v4.6.0
lttng-modules-modalix  frequent  local  -       2.14-1   stable-2.14

3 packages: 3 local, 0 remote
```

- `BUILD` previews what the default `sbp package` (`-g frequent`) would do: `local` (a `frequent`
  package, or any package already fully built in the workspace, which a build keeps rather than
  re-importing) or `remote` (a `rare`/`opensource` package that run imports from `DAILY_MIRROR`;
  `sbp package -g all` builds it like the others). This manifest has only `frequent` packages,
  so every row here is `local`.
- `STATUS` is the last build task completed for the package in the local workspace (`fetch`,
  `patch`, `deps`, `configure`, `build`, `install`, `package`); `present` when the package is
  in the local repository without a local build (imported from the mirror, or built then
  cleaned); or `-` when neither. It is handy for spotting a package that has not been built or
  imported as expected.

Loader logging is shown only with `--debug`.

### `sbp import`

`sbp import [-c manifest] [-g groups] [-p names] [--force]` (default `-g rare,opensource`)
imports the selected groups' `.deb`s from `DAILY_MIRROR`, which it needs, into the local
reprepro repository without building anything. Packages already present in the local
repository are kept as they are (a locally built version wins over the mirror's). `sbp package`
runs the same import automatically for unselected rare/opensource groups; the explicit command
is for repo-only workflows, e.g. preparing an image build that needs no package build. This
repository's manifest has neither default group, so here `sbp import` needs `-g all`; without
it, it reports that nothing matches.

- `-p, --packages` narrows the import to packages whose name contains one of the given
  substrings (e.g. `-g all -p lttng`), like `sbp package -p`.
- `-f, --force` re-imports the selected packages even when already present, replacing the
  local copy with the mirror's version — use after the mirror was rebuilt. An identical
  version is a no-op; a package absent from the mirror keeps its local copy.

## Environment variables

Read by the build and package tasks:

| Variable | Meaning | Default |
|----------|---------|---------|
| `SBP_WORKSPACE` | Root of the build workspace (also `--workspace`). | `/var/tmp/rucksack` |
| `BUILD_TYPE` | `release` / `pre-release` / `daily` / `custom` — controls version stamping. | `custom` |
| `BUILD` | Build number used in the version string; also the kernel package's revision (`6.18.3-<BUILD>`). | `0` (the kernel: `1`) |
| `BUILDTIME` | Build timestamp (`YYYYMMDDHHMM`). | now |
| `REPO_PUSH` | Where packages are published: `http://localhost` is the local reprepro repository; any other host gets them over ssh/scp as `USER`, and must be in `known_hosts`. | `http://localhost` |
| `REPO_ROOT` | Repository root on that host (`BUILD_TYPE` is appended). | `/var/www/html/deb/` |
| `REPO_PULL` | Comma-separated apt repositories that dependencies are installed from; sbp writes them into `simaai.list` (see below). | `${REPO}/deb/${BUILD_TYPE}` |
| `REPO` | Base URL of that default apt repository. When set, dependencies that are not built yet are not added to the run. | _(unset: `http://localhost`)_ |
| `KEY_PATH` | Key that apt checks the repositories other than localhost against (`signed-by`). | `/etc/apt/trusted.gpg.d/simaai.gpg` when present, else `/usr/share/keyrings/custom-repo.gpg` |
| `DAILY_MIRROR` | apt repository that packages are imported from: by `sbp import`, by `--fetch-deps`, and for the `rare`/`opensource` groups that a run with `frequent` does not build (this repository's manifest has none). | _(none: required for those)_ |
| `SBP_MIRROR_INSECURE` | `1` (or `true`, `yes`) accepts an https `DAILY_MIRROR` whose certificate is not in the system CA bundle. | _(unset: verified)_ |
| `GIT_CACHE_BYPASS` | `1` (or `true`, `yes`) clones each source directly, without sbp's local git cache. | _(unset)_ |
| `SBP_CCACHE`, `CCACHE_DIR`, `CCACHE_MAXSIZE` | ccache on or off, its folder and its size (see `--ccache`). | on, the workspace's `ccache/`, `10G` |
| `DEBEMAIL`, `DEBFULLNAME` | Who `dch` writes into the changelog of a package built from its own `debian/` folder. | `DEBEMAIL`: `<USER>@localhost` |
| `USER` | SSH user for a remote `REPO_PUSH`. | `anonymous` |

The kernel config also reads `FIT_SIGN_KEYDIR` and `FIT_SIGN_KEYNAME`, which sign its FIT image
when the kernel source makes one (SiMa.ai's 3.0 kernel, today's `master` on GitHub, does):
set both or neither (see `configs/packages/kernel/linux.yaml`).

## Running sbp from this repository

`pib package` sets all of this up in its container, except arm64 emulation on an amd64 host,
which `pib doctor` registers once per host boot. To run sbp yourself, on an eLxr or Debian
host or container, you need:

- **Where to run it:** the repository root, since the default manifest path is relative to it.
  Run sbp in place with `PYTHONPATH=pkgbuild python3 -m sbp.cli package …`, with its Python
  dependencies from apt:
  `apt-get install python3-click python3-omegaconf python3-rich python3-yaml python3-graphviz python3-apt`.
  To install it with pip instead: eLxr and Debian 12 or later mark the system Python as
  externally managed, so use a virtual environment that also sees the system's `python3-apt`
  (sbp imports it, and pip cannot install it). That needs `python3-venv`:
  `apt-get install python3-venv python3-apt`, then
  `python3 -m venv --system-site-packages .venv && .venv/bin/pip install ./pkgbuild`, and run
  `.venv/bin/sbp`.
- **Privileges:** root, or passwordless `sudo` for `apt-get` and `reprepro` (sbp runs `sudo -n`).
- **The apt source sbp rewrites:** `/etc/apt/sources.list.d/simaai.list`, writable by the build
  user, with one line ending in `#simaai repo`, for example
  `deb [signed-by=/usr/share/keyrings/custom-repo.gpg] http://localhost/deb/custom agate non-free #simaai repo`.
  sbp replaces that line with the repositories of `REPO_PULL` and runs `apt-get update`.
- **A local repository:** a signed reprepro repository at `${REPO_ROOT}${BUILD_TYPE}` (by default
  `/var/www/html/deb/custom`) whose `conf/distributions` has `Codename: agate`,
  `Components: non-free`, `Architectures: source arm64 amd64` and `SignWith`; its public key at
  `/usr/share/keyrings/custom-repo.gpg`; and an http server that publishes it at
  `http://localhost/deb/`, so that `apt-get update` can read it.
- **arm64 packages on an amd64 host:** `dpkg --add-architecture arm64`, an apt source for arm64,
  the cross toolchain (`gcc-aarch64-linux-gnu`, `g++-aarch64-linux-gnu`), and for `smifb` and
  `lttng-modules` a host that runs arm64 programs: the kernel's headers package carries arm64
  build tools (`scripts/basic/fixdep`, `scripts/mod/modpost`), so install `libc6:arm64` and
  register qemu-user for arm64 with binfmt_misc.
- **Tools pip does not install:** `python3-apt` (the apt bindings are intentionally not a pip
  dependency), `git`, `dpkg-dev`, `devscripts`, `debhelper`, `fakeroot`, `reprepro`, `rsync`,
  `wget`, `graphviz`, and `ccache` unless you pass `--no-ccache`.
- **The kernel source:** `configs/packages/kernel/linux.yaml` builds the tip of `master` of
  github.com/SiMa-ai/simaai-linux, SiMa.ai's public repository of squashed releases. Today that
  is the 3.0 release, whose kernel package carries a FIT (`/boot/fitImage`), signed when
  `FIT_SIGN_KEYDIR` and `FIT_SIGN_KEYNAME` are set. From a source without SiMa.ai's FIT step,
  the Palette SDK's `pib build` refuses the image ("the image lacks /boot/fitImage"). sbp takes
  the tip when it first fetches the source and keeps that checkout until `-t clean+` or
  `-t rebuildupdated`. For another kernel, change its `url` and `branch` (or add a
  `commit-id`), or use the Palette SDK's `pib package`, which takes `--kernel-url`,
  `--kernel-ref` or `PIB_KERNEL_SRC`.

Then build with `sbp package -g all` (`.venv/bin/sbp`, or in place
`PYTHONPATH=pkgbuild python3 -m sbp.cli package -g all`).

`pip install ./pkgbuild` leaves `pkgbuild/build/` and `pkgbuild/sbp.egg-info/` behind, the
virtual environment is `.venv/`, and sbp writes `sbp.log` into the directory it runs in; this
repository's `.gitignore` covers them.

The distribution is named `sbp`, like an unrelated project on PyPI (Swift Navigation's libsbp),
which also installs a top-level `sbp` package: never run `pip install -U sbp` over this one.

Downloads: the `.deb`s that sbp imports from `DAILY_MIRROR` are not checked against a signed
index (only TLS protects an https mirror), and the `.deb`s it fetches into a package's sysroot
are not compared with apt's hashes. Import only from a mirror you trust. With this
repository's manifest only `sbp import` and `--fetch-deps` import anything: `sbp package`
without `--fetch-deps` builds every package it selects.
