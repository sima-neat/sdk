# Build The SDK Image Locally

The CI-published SDK image is the recommended path for most users. Build locally when you need to test Dockerfile changes, add sysroot packages, or create a private development image.

## Prerequisites

- Docker Engine installed on the host build machine.
- Access to any private package sources required by the build.
- Optional: `qemu-user-static` if your workflow needs to execute non-native target binaries during cross-architecture builds.

```bash
sudo apt install qemu-user-static
```

The normal SDK image build does not require `qemu-user-static` when the container is built for the host's native architecture and only carries an `arm64` sysroot for cross-compilation.

## Palette Image Builder

Custom board images are built with the separate
[Palette Image Builder container](palette-image-builder.md). Pull its published
image and use `pib`; it is independent of the main SDK image build below.

## Build

Build the default local image:

```bash
./build.sh
```

By default, this builds `sdk:latest`.

Build with a custom image name and tag:

```bash
./build.sh sdk 3.0.0
```

By default, `build.sh` loads the completed native-architecture image into the local Docker
daemon. It can instead push directly from Buildx, avoiding a second local image load and
registry upload:

```bash
BUILDX_OUTPUT=push ./build.sh ghcr.io/sima-neat/sdk test
```

The helper also supports a registry-backed BuildKit cache:

```bash
BUILDX_OUTPUT=push \
BUILDX_CACHE_FROM=ghcr.io/sima-neat/sdk-buildcache:develop-x86_64 \
BUILDX_CACHE_TO=ghcr.io/sima-neat/sdk-buildcache:my-branch-x86_64 \
./build.sh ghcr.io/sima-neat/sdk-my-branch test-x86_64
```

`BUILDX_CACHE_FROM` and `BUILDX_CACHE_TO` are cache references, not runnable SDK image
tags. Do not pass credentials, tokens, or other secrets through Docker build arguments or
write them into cached layers.

The build helper supports both `aarch64` and `x86_64` hosts and automatically selects the matching Docker platform for the current machine.

Example output:

```text
Building sdk:latest
Host architecture: arm64
Docker platform: linux/arm64
```

## CI Build Cache

The Docker build workflow publishes each native-architecture image directly from Buildx.
Branch builds import both their independent GHCR cache tag and the `develop` fallback,
then update only their own tag in the `sdk-buildcache` package. The architecture suffix
prevents x86_64 and aarch64 writers from colliding.
Pull requests import the target branch cache but do not update it, so untrusted or
speculative changes cannot poison a shared cache. Release tags reuse the matching
`release-X.Y` cache without modifying it.

The cleanup workflow removes cache versions belonging only to deleted branches and prunes
untagged cache versions after seven days. The package is an implementation detail of CI;
SDK consumers should continue pulling images from the normal `sdk` or branch-specific SDK
packages.

The ARM64 sysroot's downloaded Debian packages use a separate BuildKit cache mount. Local
BuildKit builders retain this mount automatically. In GitHub Actions, the workflow restores
it with `actions/cache` and injects/extracts it with the BuildKit cache-dance action because
registry-backed BuildKit layer caches do not export cache-mount contents. Both native image
architectures share the cache: they build the same ARM64 target sysroot.

The cache key includes the resolved immutable platform version, a hash of the sysroot
download inputs, and a unique workflow-run suffix. Each run restores the newest compatible
package cohort as a seed, downloads only changed packages, and saves its final state under
a new immutable key. The rolling key is required because GitHub cache entries cannot be
overwritten: without it, a repaired package or dependency update would be lost after the
build. Before reuse, every package is checked against cached source URI metadata and its
Debian package name, architecture, exact version, and repository SHA-256; invalid entries
are replaced through a temporary file and atomic rename. The cache mount is outside the
image filesystem and is never copied into the published SDK image.
Each build log reports downloaded and cached package counts and byte totals so cache savings
can be monitored directly.

Neat Core and Neat Apps source trees embedded in the image are selected by the `ref` values
in `deps/manifest.json`. Before Buildx starts, `build.sh` resolves release tags and
`branch:latest` references to full Git commit SHAs. Those resolved commits become Docker
build arguments, so moving a branch invalidates the source-installation layer without
duplicating package and source selections in the manifest.

Core is optional while a new SDK/Core release pair is being bootstrapped. If the requested
Core Git ref or published artifact does not exist yet, or its artifact metadata is
incompatible with the selected platform, the SDK build continues without bundled Core
binaries or source trees. Other installation failures remain fatal. Every build rechecks
Core availability even when Buildx imports a registry cache, so rebuilding the same SDK
commit after the Core artifact is published includes it automatically.

The build log prints a `Neat Core bundle result` summary. `/etc/sdk-release` records
`Neat Core`, `Neat Core Requested`, and `Neat Core Reason`; an image without Core uses the
`platform-cross` profile so smoke tests and DevKit synchronization do not assume those
resources exist.

The `sima-cli` dependency is also selected by `deps/manifest.json`. Release refs such as
`v2.1.15` install that exact PyPI version. A branch ref may use `main:latest`; `build.sh`
resolves `latest.tag` before invoking Buildx and passes the resulting artifact commit into
the Docker build, so a new branch artifact invalidates the cached installation layer.

## Platform 3.0 package selection

`build.sh` and Dockerfile-only builds default to platform `3.0.1`, the official
`release` APT channel, and the `debian:trixie` GCC 14 toolchain. The official
SiMa repository uses the `agate` suite and verifies packages with the SiMa key:

```text
deb [arch=arm64 signed-by=/etc/apt/trusted.gpg.d/simaai.gpg] https://repo.sima.ai/elxr/deb/release agate non-free
```

The firmware release is `3.0.1_master_B2798`. The official Palette Debian
package version is `3.0.1`, and its base-files package records
`3.0.1_master_B2796` in `/etc/packageinfo`. Target dependencies continue to come
from Debian 13 Trixie.

A release image reads Debian from `snapshot.debian.org`, not from the live
archive. The live archive serves only the newest version of each package, so a
later Debian update would make the versions in the image's sysroot impossible to
download again. The first `configure-apt-repos.sh` run of an image build resolves
the current snapshot of the `debian` and `debian-security` archives and records
both in `/usr/local/share/sima-sdk/debian-snapshot`:

```text
debian=20261117T143434Z
debian-security=20261117T150737Z
```

The sysroot is built from those snapshots, and every later run in that image
reuses the record. The exact versions listed in
`var/lib/sima-sdk/sysroot-packages.tsv` therefore stay available to `apt-get`
for as long as the image is used. The `daily` and `pre-release` channels keep
following the live archive.

CI uses the official release by default on develop, other branches, and tags.
The manifest's `sdk-version` defines the SDK identity for branch images, including
`develop-latest`. It is independent of `platform-version`, which selects the
underlying platform packages. SDK `3.0.0.2` therefore selects Model Compiler
`3.0.0.2` when built on platform `3.0.1`. Numeric release tags override the
manifest SDK identity for tagged images.

An empty workflow platform selector uses the manifest's `platform-version`.
An explicit `3.0.0` selector requests the latest daily revision; an exact
`3.0.0~gitTIMESTAMP.COMMIT-BUILD` or `3.0.0~preBUILD` selects daily or pre-release
packages respectively. CI resolves that selection once for both architectures.
Floating selectors are rejected on
`main`, `release-*`, and tags; use an exact revision for those refs.

## Select the platform

`elxr_version` in `deps/manifest.json` is the only place that selects the eLxr
platform build, for example `3.1.0_develop_B3120`. For an official release,
`sdk.sysroot-version` adds the release pin, for example
`3.0.1_master_B2796` with `"sdk": {"sysroot-version": "3.0.1"}`. Nothing else in
the repository names the build.

`build.sh` and the Docker workflow pass the manifest to the shared
`sima-neat/.github` resolver, which works out the apt channel and the exact
platform package version:

| `elxr_version` | Official pin | Channel | Platform version |
|---|---|---|---|
| `X.Y.Z_develop_BN` | none | `daily` | `X.Y.Z~gitTIMESTAMP.COMMIT-N` |
| `X.Y.Z_master_BN` | none | `pre-release` | `X.Y.Z~preN` |
| `X.Y.Z_master_BN` | `X.Y.Z` | `release` | `X.Y.Z`, checked in `https://repo.sima.ai/elxr/deb/release` |

The resolver is downloaded at the commit pinned in `deps/shared-tooling.json`
and must match the SHA256 recorded there. To move the SDK to a new build, change
`elxr_version` (and the official pin, if any) and nothing else.

For experiments, set both `SDK_APT_CHANNEL` and `BASE_SDK_VERSION`, or use the
workflow's `pre_release_base` input. Tag builds refuse `pre_release_base`, so a
tagged SDK always matches its manifest. Setting only `SDK_APT_CHANNEL` is
accepted only when it matches the manifest's channel.

## Add packages or change the platform revision

For the 3.0 SDK, rebuild the image to change the platform revision or add target
packages. For example:

```bash
SDK_PKG_LIST=libpgm-dev ./build.sh sdk 3.0.0
```

To select a particular mirrored revision, set `SDK_APT_CHANNEL=daily` and
`BASE_SDK_VERSION=3.0.0~gitTIMESTAMP.COMMIT-BUILD`. `sysroot list` and `sysroot status` inspect the installed
inventory. The legacy in-place updater and package installer are unavailable
for daily images because they apply older repository and kernel-header pins.

## NEAT Insight Version

To make an Insight upgrade permanent in the image, rebuild the SDK image with the desired Insight channel and version:

```bash
NEAT_INSIGHT_BRANCH=main NEAT_INSIGHT_VERSION=latest ./build.sh sdk 3.0.0
```

## Explicit daily builds

For a local build of the newest mirrored daily revision instead of the
manifest's build, set `SDK_APT_CHANNEL=daily` and `BASE_SDK_VERSION` to a
platform base such as `3.1.0`; the helper resolves the newest mirrored Palette
`~git` revision for that base.
Dockerfile-only daily builds perform the same resolution. Local resolution
requires `curl`, `gzip`, Python 3, and `dpkg`. Daily builds omit bundled Neat Core;
official builds attempt to bundle the compatible Core selected by the manifest.

Daily builds resolve development packages together with the platform sysroot,
using Debian 13 package names and Python 3.13. The development package set
includes the matching SiMa platform development packages (memory, logging,
tracing, A65 apps, AppComplex, heap, MLA runtime, PCIe, pipeline, GStreamer,
and codec), plus LTTng-UST, JsonCpp, OpenCV, and ZeroMQ C++ headers for internals
builds. The later overlay step only
repairs linker paths; it does not install the legacy Bookworm packages or kernel
header pin.

The `daily` channel uses `https://debian.neat.sima.ai/daily`, suite `agate`,
plus Debian 13 `trixie` target dependencies. It does not add the legacy
Aria/Bookworm platform fallback. Agate components have independent versions;
resolution honors dependency constraints, prefers the newest mirrored component
version whose build number is no later than the selected Palette build, and
uses Debian 13 for general dependencies. Actual package versions and hashes are
validated and recorded in the sysroot inventory. Debian virtual-package
providers (including `t64` replacements) and merged-`/usr` aliases are handled
when assembling the target filesystem. A GStreamer C++ link check runs against
the extracted sysroot during image construction. This is not a complete archive
snapshot of Debian: general Debian dependencies follow current Trixie updates.

These images use `platform-cross`: no matching Core artifact or Core/Apps source
checkout is required or bundled. Daily builds keep the Ubuntu host and source
GCC 14 from Debian 13, matching the compiler generation in the upstream eLxr
SDK. Trixie is the default toolchain source throughout this branch.
Test Core builds against the new sysroot before promoting these experimental images.

For a local build with a known mirrored version:

```bash
SDK_APT_CHANNEL=daily \
BASE_SDK_VERSION=3.0.0~git202609090513.9e68a68-1218 \
REQUESTED_PRE_RELEASE_BASE=3.0.0 \
./build.sh sdk-3.0.0-prep local
```

`/etc/sdk-release` records the daily repository, exact platform version, base
`3.0.0`, and `Neat Core = not bundled`. Update an existing daily SDK with an
exact mirrored version:

```bash
sudo sysroot update 3.0.0~git202609070138.4a147cf-1157
sysroot status
```

Daily and 3.x pre-release images accept either exact version format with the
same platform base. `~gitTIMESTAMP.COMMIT-BUILD` selects the daily mirror;
`~preBUILD` selects the master pre-release mirror. For example:

```bash
sudo sysroot update 3.0.0~pre2372
sudo sysroot update 3.0.0~git202609070138.4a147cf-1157
```

Each update resolves packages using an isolated APT source list and cache for
that channel plus Debian Trixie. Image-default repositories and package pins do
not participate. `/etc/sdk-release` stays unchanged; `sysroot status` reports
the active sysroot revision, and rollback restores the previous generation.
Stable release images retain their existing update behavior. The default
development package set excludes `appcomplex-dev` and `simaai-memory-lib-dev`.
They can be explicitly requested with `SDK_PKG_LIST` on channels where they are
available, and may still be installed if required by another package.
 `--dry-run`
resolves packages without modifying the active sysroot. Repeating the active
revision skips reinstalling only when the requested `SDK_PKG_LIST` is unchanged.
Changing that list rebuilds the sysroot at the same revision. Both amd64 and
arm64 SDK hosts resolve arm64 target packages.

The active sysroot is a real directory at `/opt/toolchain/aarch64/modalix`.
Each update extracts and validates a replacement in a temporary sibling directory,
records package versions and SHA256 checksums, and checks the SDK compiler.
It adjusts package configuration paths to the final location before replacement.
Obsolete files are not carried forward. Include additional development packages
explicitly with `SDK_PKG_LIST`. `/etc/sdk-release` still describes the image.

Stop builds before updating or rolling back. Replacement is not atomic; do not
start builds until the command succeeds. Reconfigure existing build directories
after changing versions. `sudo sysroot rollback` restores the previous sysroot.
One complete backup is kept under `modalix.update/previous`; the next update
replaces it. If replacement is interrupted, rerun the update to restore the
backup before retrying. Failed extraction leaves the active directory untouched.
Existing images using the symlink layout must be recreated from the refreshed
image. Updates are serialized by the existing lock.
Daily `--latest` and standalone `sysroot install`/`remove` remain unsupported.
Existing `~preN` updates are unchanged.

The SDK build environment exports `-march=armv8.2-a+crypto -mtune=cortex-a65`:
the architecture flag controls permitted instructions, while the tuning flag
optimizes scheduling for Cortex-A65 without selecting additional ISA features.
The smoke suite compiles C and C++ with the exported flags and `-Werror` to catch
conflicting target options in initialized interactive environments.

### Code-server pin

`deps/manifest.json` owns the exact `code-server.version` and archive SHA-256
values for both amd64 and arm64. The Docker install layer reads and validates
these pins directly, including when invoking Docker without `build.sh`; there
are no separate version defaults or checksum overrides in the Dockerfile.
Update the version and both hashes together in a reviewed PR. Image smoke tests
compare the installed server with this manifest.
