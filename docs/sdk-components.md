# SDK component compatibility and qualification

`components.json` is the reviewed compatibility catalog for Model Compiler, Codex,
Claude, and the image-bundled Codex and Claude Code CLIs. `deps/manifest.json` separately selects the code-server
release and its two archive checksums.

## Selection and installation

The schema version is `1`. `revision` increases when compatibility data changes.
`build_sdk_version` selects the CLI versions for an SDK image build. Each exact SDK
key in `sdks` declares explicit SDK release aliases, supported host architectures,
code-server/VS Code engine **pairs**, qualification status, and exact
component IDs, versions, URLs and SHA-256 values. SDK identity comes from
`SDK Release` in `/etc/sdk-release`, not the platform/sysroot version. Tagged SDK
image builds additionally require the selected build cohort to be qualified and
to explicitly list that tag as a supported SDK release.

For release-branch images such as `release-3.0-<commit>`, the resolver uses the exact
numeric SDK identity from `SDK Version` in `/etc/sdk-release` (written from
`deps/manifest.json` at image build time). Its major/minor version must match the
branch line, and the complete version must appear in the catalog's `sdk_releases`.
For example, `release-3.0` with SDK identity `3.0.0.2` selects the same cohort as
`v3.0.0.2`. This applies to setup, the code-server wrapper, and the Neat panel.
It preserves candidate/revocation, architecture and exact engine-pair checks.
Missing, mismatched or unmapped identities fail setup; neither `Platform Version`
nor the catalog's `build_sdk_version` substitutes for the image's SDK identity.
Commit-suffixed development refs such as `develop-<commit>` and feature branches
also use their exact embedded SDK identity and require a qualified catalog mapping.
They never substitute the catalog build default. Bare unknown refs retain their
existing policy.

This resolution requires a rebuilt release-branch image containing the updated
resolver. Publishing a catalog alone cannot fix older images, whose resolver
accepts only numeric `SDK Release` values. Until that image is available, install
`sima-cli neat install sdk@v3.0.0.2`. Existing containers must be recreated using
the updated image to pick up the resolver change.

In the Neat panel, an unknown release or development branch falls back to the
`build_sdk_version` entry when no exact SDK release mapping exists. The default
entry may be `qualified` or `candidate` and must match the current architecture and exact
code-server/VS Code engine pair. Its exact extension versions, artifact checksums,
and persistent update pins still apply. The panel labels this as a pinned fallback;
it does not claim qualification for the SDK release. An exact candidate mapping
also permits installation in the panel using its own pins, without candidate test
environment flags. Candidate fallbacks are labelled **Pinned candidate fallback**.
An existing SDK mapping (including a candidate or revoked entry) or an explicit
test selection never falls through to the default entry. Revoked entries remain
blocked. Shell installation and tagged image
builds retain their exact SDK mapping requirements.

The Palette SDK environment card displays the selected cohort, target versions,
and installed CLI version; agent cards show installed and target versions.
Install verifies the downloaded VSIX checksum and package identity/version.
A successful editor command must retain the expected version and persistent
update pin in the editor profile before the UI offers Reload. A different installed
version shows a warning and **Update to Qualified Version**; a matching but unpinned
installation offers the same repair action with an automatic-update warning.
The action reinstalls the exact VSIX and verifies its pin. Candidate test sessions
use **Update to Candidate Version** and do not claim qualification. Open is blocked
until the active version and persistent pin match the selected cohort.

If an already installed extension has frozen the editor, close the browser and
repair it from the SDK shell with `code-server --install-extension openai.chatgpt
--extensions-dir "$HOME/.local/share/code-server/extensions"`. The same resolver
and qualification checks apply; this path does not require a responsive workbench.

The code-server CLI wrapper enforces the same policy for bare agent IDs used by
`sima-cli sdk setup`, including explicitly requested versions. Other extension
IDs and ordinary server commands retain the upstream CLI contract. Installing
local exact VSIX packages uses upstream pinned-version behavior to avoid silent
gallery auto-updates. This controls SDK-managed installation, not deliberate
administrator replacement of files or packages.

The last validated online catalog and artifacts are cached in the extension's
global storage. A network outage can use that catalog or the image-bundled copy.
Palette environment details are read locally, and catalog/registry checks run
independently of the page. Online catalog checks time out after eight seconds.
Installed matching, pinned extensions remain openable without internet access.
Offline install/update uses only a previously cached VSIX, rechecks its checksum,
and immediately asks the user to reconnect if the package is missing or corrupt.
The bundled catalog alone does not include the extension packages. Palette labels
the offline catalog and explains the cache requirement; cloud agent use, fresh
downloads, GitHub links, and repository cloning still require internet access.
Malformed online data and known revocations fail closed instead of using stale
qualified data. Downloaded cache files are hashed again before use. Downloads
have time/size limits and redirects remain restricted to known artifact hosts.
The Codex CLI installer consumes the same catalog, verifies the pinned npm
archive, and checks `codex --version` after installing it. Its native optional
packages are versioned by the pinned upstream npm package.
The Claude Code installer verifies the exact Anthropic Linux binary checksum for
the image architecture, installs the binary in `/usr/local/bin`, and checks
`claude --version`. For pin updates, use the checksums from [Anthropic's signed
release manifest](https://code.claude.com/docs/en/setup#binary-integrity-and-code-signing).
SDK images set `DISABLE_AUTOUPDATER=1` to keep background updates from changing
the bundled version. The SDK pull request builds also verify Claude Code and
`tmux` as an unprivileged user on both architectures.

## Candidate qualification

New cohorts start as `candidate`. The initial 3.0.0 mapping is a **test candidate**,
not a customer qualification: Codex 26.908.40401, Claude 2.1.316, Codex CLI 0.153.4.
The reported Codex 26.1021.22027 freeze is excluded from that cohort.

To test a candidate in a disposable SDK container, set these environment values
before starting the extension host:

```text
SIMA_SDK_COMPONENTS_ALLOW_CANDIDATE=1
SIMA_SDK_COMPONENT_TEST_VERSION=3.0.0
```

The second setting selects a candidate for development images. Without it, the
panel can fall back to a qualified or candidate default entry. It is an exact test SDK
key, not a general fallback. Palette labels the result **Candidate test**.
Shell installation accepts candidates only with the explicit test settings;
the panel also allows visibly labelled pinned candidate fallbacks.

For each supported architecture and engine pair:

1. Record the SDK image digest, code-server and Code versions, exact agent and
   CLI versions, Chrome version, and installation checksums.
2. Install each agent and both together through Palette and the SDK CLI path.
   Verify the installed versions and pinned metadata, repair/downgrade, reload,
   service restart, and preserved update policy.
3. Check editor responsiveness, file edit/save, terminal creation, reconnect,
   agent startup, and the known startup-freeze regression. Retain redacted browser
   and extension-host diagnostics on failure.
4. Complete account sign-in and basic authenticated agent use manually where
   automation cannot do it. Do not record credentials or chat content in evidence.
5. Record results for every declared architecture/engine pair and the approval
   in the PR and qualification documentation. Change status to `qualified` only
   when the matrix has passed. Review the recorded results before promotion; CI
   validates compatibility data and the publication gate. The runtime catalog
   carries status, not evidence links, notes, or approval records.

Run `node --test vscode-extension/test/*.test.js`,
`python3 tests/sdk/test-components-publication.py`, and
`node scripts/components-catalog.js validate` for fast regression checks.
The opt-in browser qualification workflow produces a report and diagnostics;
its unauthenticated smoke alone cannot promote a candidate.

## Publication and rollback

The public URL is `https://artifacts.neat.sima.ai/sdk/components.json`.
Normal publication runs only after a successful `Build SDK Docker Image` push
build on `main`. The publisher additionally verifies that the exact checked-out
SHA is the current main head and is a merged PR commit. There is no manual
workflow trigger or committed command-line bypass. PRs, other branches, tags,
failed builds and unrelated repositories cannot publish. Main is checked again
immediately before upload; concurrency serialization, revision/ancestry checks,
and conditional S3 writes prevent an older/in-flight run overwriting a newer one.

Publication uses the Vulcan production artifact bucket and its customer-managed
KMS key, sets JSON/no-cache response metadata, records source SHA and manifest
hash, and invalidates the exact CloudFront path. Existing S3 versions provide
recovery evidence. To roll back or revoke a cohort, increase the manifest revision
and merge a reviewed change into main; do not independently edit production data.

The initial manual **candidate-only** upload was explicitly authorized for this
task before merge. It is marked `publication.manual_test: true`, uses the same
checksum/schema validation, and does not establish a general bypass of the
normal merge gate. The one-time operator script is outside the repository.

## Setup resolver interface

SDK images expose a versioned JSON interface for external setup clients:

```sh
sdk-components resolve --json
sdk-components install --json --extension anthropic.claude-code@2.1.316 \
  --extensions-dir "$HOME/.local/share/code-server/extensions"
```

Run both operations as the editor user with that user's `HOME`. `resolve` emits
one JSON object with `schema_version: 1`, `available: true`, `sdk_release`,
`cohort`, `status`, `source` (`online` or `offline`), `architecture`, `code_server`,
`vscode`, and an `extensions` map from managed extension IDs to exact versions.
It uses the same `ComponentCatalog` resolver, SDK release aliases, architecture,
engine detection, catalog cache, revocation rules and candidate-test settings as
the SDK code-server wrapper. It does not enable the panel's SDK fallback policy.

`install` accepts one managed ID with an exact expected version and an absolute
extension-directory path. It routes through the enforcing code-server wrapper,
which rechecks qualification, downloads/verifies the selected VSIX, and verifies
both the installed version and persistent profile pin. A changed target version
is rejected rather than silently replacing the version shown during setup.
Installation always runs even for a matching version so missing pins are repaired.
On success, stdout contains `schema_version: 1`, `installed: true`, and
`extension: "publisher.name@version"`; installer diagnostics go to stderr.

Failures return nonzero and a JSON object with `schema_version: 1`,
`available: false`, and `error`. Consumers must not treat an unavailable mapping,
revocation, unsupported engine, corrupt catalog or network/cache failure as an
invitation to choose another version. This interface is optional for sima-cli setup: existing qualification-aware
images continue to install managed agents through the shipped code-server
wrapper, with versions reported after installation. New images can provide this
interface to also expose structured version previews. No SDK patch is required
for the companion CLI fix to work with the existing wrapper.

## Model Compiler selection

The top-level `model_compiler` map uses exact SDK versions as keys, separately
from editor cohorts. Each entry declares the compiler `version`, supported
`architectures` (`amd64` and/or `arm64`), and `installer` (`neat` or `legacy`).
For example, SDK `3.0.0.2` selects compiler `3.0.0.2`; SDK `3.0.0.0` selects
compiler `3.0.0`. Sharing an editor cohort never implies compiler compatibility.

`sima-cli sdk setup` reads the published catalog directly and selects using
`SDK Version` in `/etc/sdk-release` (retaining all four numeric components).
The `neat` installer uses `model-compiler/{arch}@v{version}`; `legacy` uses
`install -v {version} tools/model-compiler/{arch}`. Catalog data cannot supply
arbitrary shell commands. Optional `bundle_sdk_version` declares the version
inside a compatible offline ZIP when it differs from the online compiler version
(for example, compiler 2.1.3.1 uses bundle SDK version 2.1.3). Otherwise the bundle
version defaults to the compiler version. Known legacy SDK 2.1.2.3 explicitly maps
to compiler/bundle 2.1.2. Package metadata and installation checks still apply.
Missing mappings, unsupported architectures, invalid data, and network failures
stop compiler setup with a clear error; there is no default compiler or version
range fallback. `--no-model-compiler` skips the optional compiler setup entirely.
Older catalogs without `model_compiler` remain valid for editor clients but cannot
resolve a compiler. Add explicit entries and increase `revision` for new SDKs. Add the
`sdk_releases` alias in the same change: an SDK image fills in a missing alias from its
bundled catalog only while the published `revision` is lower than the bundled one. A test
requires both entries for the `sdk-version` in `deps/manifest.json`.
The normal reviewed main-build publication workflow publishes the catalog.
