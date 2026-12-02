# Palette Image Builder container

A standalone companion to the Palette SDK. Customers start with
[Create a custom Modalix image](../docs/palette-image-builder.md) and install with
`sima-cli neat install sdk/pib`. This directory is not copied into the main SDK
image. sima-cli uses the generic metadata installer; PIB commands stay in the
container. Manual Docker installation is also supported.

`pib --version` reports the SDK repository build identity: the exact release tag
for a release build (for example `v3.0.0.2`), otherwise the branch and short Git
hash (for example `develop-abc1234`). Branch slashes become underscores, matching
the SDK release reference. This identity is embedded in the image and OCI labels;
it is separate from the platform release that PIB builds. Source checkouts or
manual builds without build metadata report `unknown-nogit`.

## Maintainer layout

- `Dockerfile`, `entrypoint.sh`, `host/pib`: container and host launcher.
- `pib/`: container CLI and inherited regression suite.
- Board templates, APT key, nginx configuration and helpers are fetched from the
  exact upstream commit in `deps/artifacts.json` during the container build.
- `RELEASE`, `CODENAME`: platform release and package suite; independent of the CLI
  package version and the SDK repository's release/container tags.
- `deps/`: hash-locked Python requirements and commit-pinned artifact URLs/checksums.
- `ci/image-config.py`: SDK-style GHCR repository/tag selection.
- `examples/custom-image/`: sample image spec, application package, overlay and hook.
- `tests/`: port regressions and full custom-SWU qualification.

The source was imported from
[SiMa-ai/swsoc-simaai-elxr-doc](https://github.com/SiMa-ai/swsoc-simaai-elxr-doc)
at `3b3ee82d4a88fe6ad67834de83fe3db6ea9539e4`. `UPSTREAM` records provenance.
Test workspaces, credentials, private keys, wheels, and binary archives are not
committed. Standard Python dependencies are downloaded from PyPI with exact wheel
hashes. SiMa Pasha and elxr-config are downloaded from the original public source
repository at the commit above and checked against recorded SHA256 values. The
eLxr base is selected by its pinned multi-platform OCI index. Do not update these
dependencies from a floating branch.

## Build and test locally

On a native Linux Docker host (amd64 or arm64):

```bash
docker build -t palette-image-builder:local \
  --build-arg PIB_VERSION="$(git branch --show-current | tr / _)-$(git rev-parse --short HEAD)" \
  --build-arg PIB_GIT_SHA="$(git rev-parse HEAD)" palette-image-builder
export PIB_IMAGE=palette-image-builder:local
palette-image-builder/host/pib doctor
```

On amd64, the image configures its packaged ARM64 emulator automatically when
started through the privileged PIB launcher. ARM64 needs no target emulation. Use native runners for container builds: QEMU
amd64 on Apple Silicon segfaulted during setuptools package configuration in the
initial PDF reproduction. That failure did not occur with the matching ARM64 base.

Run CLI regression tests and the full artifact-generation test:

```bash
docker run --rm --network none --entrypoint bash \
  -v "$PWD/palette-image-builder:/source" -w /source \
  "$PIB_IMAGE" -lc \
  'tests/run-unit-tests.sh'
palette-image-builder/tests/smoke.sh
```

The smoke test requires an output directory that does not exist yet (`test-output/`
by default; `PIB_TEST_OUTPUT` overrides it). It claims that directory atomically
before enabling cleanup. Cleanup, including the Actions fallback, requires its
ownership marker to match the current run. Existing or unclaimed output is left
untouched. It copies the checked-in sample via `pib init --example custom-image`, checks
that the installed spec matches the source, generates a local CA, packages/signs
the sample application, and builds/signs/verifies the image; and reads the
signed SWU's rootfs to prove all customizations and the CA reached the payload.
It does not contact a board. Private signing material is removed on success or failure. On the ARM64 job,
CI also builds the pinned `neat-minimal` example with system PyNeat and pip,
verifies its runtime and SSH login, and publishes its signed SWU and matching
public CA under `sdk/neat-minimal` on Vulcan. Qualification logs, SBOMs,
checksums, and manifests are retained.

## CI and GHCR naming

The SDK Docker workflow builds PIB in parallel with the SDK. Native Vulcan
Ubuntu 24.04 `amd64` and `arm64` jobs build the container and run its regression
suite. Portable installer tests run on Linux, macOS and Windows. The publish job
combines the tested architecture digests into a multi-platform image.

After PIB publication and installer verification, the SDK workflow calls
`.github/workflows/pib-swu.yml` with the immutable container digest. A single
GitHub-hosted ARM64 job builds and qualifies `neat-minimal`. It pulls the published
container and verifies that its revision matches the source commit, then adds only
the example's platform configuration. SWU generation does not rebuild the PIB
engine. Signed payload, pinned versions, credentials, and SSH checks must pass
before the Neat SWU package is published to Vulcan. CI does not build the generic
`custom-image` SWU or run a full SWU build under x86-to-ARM emulation.

SDK publication waits for the PIB installer, but does not wait for sample SWUs.
The shared SDK `latest.tag` may therefore advance before the sample package is
ready. For sample downloads, select the commit from a successful **Sample SWU
images** job, as described in the [download guide](../docs/palette-image-builder.md#download-the-ci-sample-image).
A failed sample build fails its workflow check without blocking SDK availability.
The overall Actions run still includes the sample jobs.

Pull requests from forks qualify the Neat minimal SWU in the local ARM container
job, without logging in or publishing. Both architectures still build the PIB
container and run its regression suite. Same-repository PRs use their push-run results
and skip duplicate builds.

Publication follows the main SDK scheme:

| Git ref | Package | Promoted tags/aliases |
|---|---|---|
| `main` | `ghcr.io/sima-neat/palette-image-builder` | `latest`, canonical `:main` |
| `develop` | `ghcr.io/sima-neat/palette-image-builder-develop` | `latest`, canonical `:develop` |
| `release-3.0` | `ghcr.io/sima-neat/palette-image-builder-release-3.0` | `latest`, canonical `:release-3.0` |
| `feature/foo` | `ghcr.io/sima-neat/palette-image-builder-feature-foo` | `latest`, canonical `:feature-foo` |
| `v3.0.0.2` | `ghcr.io/sima-neat/palette-image-builder` | `v3.0.0.2`, `v3.0-latest` |

All non-PR builds also produce commit SHA, `staged-<SHA>`, `<SHA>-x86_64`, and
`<SHA>-aarch64` tags. Release tags accept `vX.Y.Z` or `vX.Y.Z.N`; release publication
does not advance the main branch's `latest`. Branch names use the SDK's lowercase
sanitization rules. The launcher extracted from an image embeds its build commit tag, rather than following `latest` on each invocation. Commit tags follow the SDK
convention and can be replaced by a rerun; use `PIB_IMAGE=repository@sha256:...`
when you require an immutable registry identity.

After GHCR promotion, the workflow publishes an installer and metadata through
the existing Vulcan publisher with `artifact_folder: pib`. This creates
`sdk/<ref>/<commit>/pib/metadata.json` without replacing the main SDK metadata or
changing its root `latest.tag` itself. The SDK workflow advances that shared pointer
only after PIB publication and install verification succeed, keeping the subfolder
available at the selected SDK commit. The package references the unit-tested multi-platform
index by digest, so Docker selects the native image. Host installer tests run on
Linux, macOS and Windows; post-publication jobs install the exact subfolder package
on native Linux x86 and ARM. The bare `sdk/pib` command becomes available when this
workflow publishes from main; feature branches use `sdk/pib@<branch>`. GHCR packages must be made customer-readable by repository
maintainers before advertising them publicly. The existing SDK package cleanup
workflow is scoped to SDK packages; automatic PIB retention/cleanup is not added
by this port.

## Updating platform inputs

Update `RELEASE`, `CODENAME`, the Pasha artifact URL/hash in `deps/artifacts.json`,
and the upstream board-input commit together. Update the pinned eLxr OCI index and elxr-config
artifact as needed. Keep standard Python versions and wheel hashes in
`deps/debsbom-requirements.txt`; record source commits in `UPSTREAM`. Update the `upstream` commit in the same
lock for board templates, the public APT key, nginx configuration and helper
scripts. The image
build downloads and verifies these inputs before installation. Do not commit the
downloaded binaries. Inspect dependency licenses/notices when changing versions.

APT packages are still resolved from signed live repositories during container
and rootfs builds. The pinning/checksums here identify sources; they do not make
APT snapshots or guarantee bit-for-bit reproducible images. Retain the tested
container digest and per-build manifests/SBOM for provenance.

Minimal-image smoke tests establish artifact generation and verification. Palette,
securepalette, physical flash/update/rollback, and fused-board secure boot require
separate qualification. The templates retain those advanced workflows without
claiming they passed this port's tests.
