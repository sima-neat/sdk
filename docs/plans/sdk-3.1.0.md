# SDK 3.1.0 integration preparation

Branch: `3.1.0-prep`, based on `develop`.

The SDK identity and platform base are 3.1.0. The initial integration sysroot is
pinned to `3.1.0~git202612020244.3e3b68e-3120`, from
`3.1.0_daily_develop_B3120`. CI, `build.sh`, the Dockerfile and release metadata
use the daily channel and this exact revision by default. A manual CI selector
can override it; leave that selector empty to build B3120. Do not substitute a
floating 3.1.0 selector when publishing the initial snapshot.

This is a platform-only SDK: daily builds exclude bundled Core/Apps and their
sources. Existing dependency refs remain available for later integration; they
are not evidence of compatibility with B3120.

## Vulcan snapshot

Push this branch to run the existing SDK Docker workflow. It builds both native
host architectures, publishes the install stub and container resources, runs SDK
smoke checks, and qualifies PIB/sample images before advancing the shared latest
pointer. Check the complete run before using `sdk@3.1.0-prep:latest`. Record the
successful commit and select `sdk@3.1.0-prep:<commit>` in downstream manifests.
Also record the resolved container digest: the install stub refers to a branch
image tag, so selecting an artifact commit alone does not freeze that image. Do not tag a final 3.1.0 release during preparation.

The current daily mirror advertises B3120 through the SHA256 index referenced by
`Release`. Use `scripts/resolve-platform-config.sh` with the exact revision to
check availability; the legacy mutable `Packages.gz` URL can be stale.

## CRACKLS preparation

Prepare the Core, Runner, Apps, Codecs, Kernels, LLiMa and Scheduler repositories
against the qualified snapshot. Inspect each repository's current manifest and
workflow before editing; the fields and dependency policies vary.

1. Select the same qualified SDK artifact and container digest, with platform base
   3.1.0 everywhere.
   Align explicit sysroot revisions with B3120 and firmware identities with
   `3.1.0_daily_develop_B3120` where applicable.
2. Build Kernels and Codecs, then Runner with its selected Kernels. Build Scheduler
   with those Runner/Codecs artifacts, preserving its Runner-locked Kernels policy.
   Qualify LLiMa against the same SDK.
3. Build Core with the qualified internal packages and LLiMa, then Apps with that
   Core artifact. Record resolved artifact receipts rather than relying only on
   branch labels or build freshness.
4. Run repository-specific checks and DevKit qualification on matching firmware.
   Compiler/setup smoke checks alone do not establish runtime compatibility.

Downstream branches and manifest edits are subsequent work. This SDK preparation
commit does not claim a published snapshot or CRACKLS qualification.
