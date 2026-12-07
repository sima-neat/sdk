# SDK Smoke Tests

This directory contains CI smoke tests that validate a published Palette SDK
container after `sima-cli sdk setup -y -n --no-model-sdk --all-extensions` starts it.
Platform-only preparation snapshots skip optional Codex/Claude browser extensions
until their SDK component cohort is qualified; they still verify automatic Neat
installation and the remaining SDK smoke checks. Full SDK builds use
`--all-extensions` to explicitly select Codex and Claude; Neat is installed
automatically. CI explicitly sets `SDK_SKIP_CODING_AGENT_INSTALL` for each profile.
The smoke suite lists installed extensions as the configured non-root editor
user, always requires Neat, and for full SDKs requires both agents with versions checked against the
SDK-qualified component resolver. Missing or mismatched installations fail
the smoke job, including for Core-less images. This verifies installation,
not agent sign-in or browser extension activation.

## Layout

- `run-smoke-tests.sh` runs on the GitHub Actions runner. It finds the running
  SDK container for `IMAGE_REF`, copies this directory into the container, and
  invokes `run-in-container.sh`. It also runs host-side tests that need to
  validate Docker-published ports.
- `run-in-container.sh` runs inside the SDK container and acts as the index for
  individual SDK smoke tests. For a `platform-cross` image it validates release
  metadata, absence of bundled Core resources, the Modalix cross toolchain, and
  the sysroot overlay without running Core-dependent examples.
- `test-resolve-platform-config.sh`, `test-write-sdk-release.sh`, and
  `test-devkit-platform-profile.sh` cover pre-release selection, image
  provenance, protected release refs, and intentional Core-sync skipping.
- `test-gcc16-build-env.sh` validates the opt-in GCC 16 environment selector,
  compiler-prefix/sysroot separation, legacy default behavior, and installer
  command syntax.
- `test-devkit-container.sh` covers registry-address translation, lazy and
  resumable DevKit Docker setup, fresh-shell helper persistence, and the
  `dk container` pull, deploy, run, and lifecycle command forwarding.
- `test-install-neat-resources.sh` covers bundled Core, unpublished and
  incompatible Core skips, explicit platform-only builds, and unexpected fatal
  installer failures.
- `test-sysroot-update.sh` covers interactive safety, exact and latest
  pre-release resolution, Platform Base enforcement, dry-run validation,
  overlay provenance, idempotence, and the shell prompt overlay marker.
- `test-sysroot-unprivileged-dry-run.sh` verifies that an ordinary user can
  resolve overlay package aliases without writing under the system APT paths.
- `test-sysroot-progress.py` verifies package download/cache and extraction
  progress summaries used by `sysroot update`.
- `test-code-server-launcher.sh` verifies the code-server launcher contract,
  password handling, OpenVSCode environment compatibility aliases, explicit
  unauthenticated mode, TLS fail-closed behavior, supervision disablement, and
  the pinned/checksummed Dockerfile installation.
- `neat-status/` validates the `neat --json` assembly/status contract.
- `insight-video-routing/` downloads a small H.264 video, streams it from the
  runner into the SDK container's published Insight video UDP port with
  `ffmpeg`, then verifies vf ingest through the Insight API.
- `container-build/` runs from both SDK architectures when Neat Core is
  installed and skips cleanly for Core-less SDK profiles. It invokes Buildx as
  a non-root SDK user in an opt-in socket-mounted SDK container, cross-compiles
  the Hello Neat C++ example, packages the executable and its runtime-library
  closure into a minimal `linux/arm64` image, and executes that image. The
  ARM64 smoke worker provides the native runtime check; the AMD64 worker repeats
  it with ARM64 emulation to validate the cross-host developer workflow.
- `hello-neat/` contains the minimal Hello Neat example from the public docs.
- `representative-builds/internals/` builds a tiny CMake target that consumes
  `NeatInternals` and its transitive sysroot dependencies.
- `representative-builds/core-api/` builds a tiny public Core API target that
  consumes the `core/develop` public API shape through `SimaNeat`, tensor
  contracts, graph headers, model headers, and policy defaults without building
  the core repository.
- `representative-builds/llima-python-extension/` builds a tiny Python C API
  extension using a host-runnable Python interpreter plus target sysroot Python
  headers/library, matching the llima cross-build shape without building llima.
- `run-in-container.sh` also exercises a temporary sysroot overlay install with
  packages representative of the llima dependency overlay.

Additional SDK smoke suites should be added as sibling directories and invoked
from `run-in-container.sh` when they run inside the container, or from
`run-smoke-tests.sh` when they need host/container boundary coverage.


## Offline publication recovery

`retry-offline-publish.yml` listens for failed offline-bundle runs after it is
merged to the default branch. It retries only the publisher job (and its dependent
latest-pointer update), reusing both retained architecture artifacts. Recognized
transient S3 upload errors include `InvalidPart`, `RequestTimeout`, `InternalError`,
`SlowDown`, and `ServiceUnavailable`. The original execution and automatic retries
are capped at three total run attempts; manual attempts count toward that cap.
Build, permission, checksum, and artifact-cleanup failures are not retried.

Automatic recovery checks out reviewed default-branch code. It checks the source
workflow/repository, current attempt, and artifact availability before requesting a
retry. Recovery events for the same run are serialized; stale events are ignored.
The original failed attempt remains in GitHub's history.

After the workflow is registered, inspect a run without rerunning it:

```bash
gh workflow run retry-offline-publish.yml --repo sima-neat/sdk \
  --ref <branch> -f run_id=<offline-run-id> -F dry_run=true
```

Run the local recovery tests with:

```bash
node --test tests/sdk/test-retry-offline-publish.cjs
```
