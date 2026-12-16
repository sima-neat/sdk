# Pre-release Debian mirror

The `Sync pre-release Debian mirror` workflow pulls the corporate repository at
`sw-web.eng.sima.ai/deb/daily` (suite `agate`, ARM64), validates it, and can publish it to the
production mirror at `https://debian.neat.sima.ai/daily`.

This is an operational mirror-transfer workflow only. It does not build or
modify the SDK container, SDK packages, or SDK installation behavior; the SDK
repository is only the home for the workflow and its synchronization utility.

The workflow runs every 30 minutes at 17 and 47 minutes past the hour and can also be started manually. Scheduled
runs publish after validation; manual runs expose an explicit `publish` switch
so the first production validation can download and verify without changing S3.
Package downloads use `apt-mirror2` with 16 asynchronous workers by default.
Manual runs can override `download_workers`; use a value from 1 through 64.
The dependency setup supports Ubuntu 22.04, 24.04, and 26.04 runners. It uses
Ubuntu's native `apt-mirror2` package when available and otherwise configures
the upstream signed Packagecloud repository after verifying its signing-key
fingerprint. The installer also normalizes Packagecloud's historical
`apt-mirror` executable name to `apt-mirror2` for the synchronization script.

## Platform 3.0 source

The source metadata is
`http://sw-web.eng.sima.ai/deb/daily/dists/agate/InRelease`. Agate advertises
only ARM64; the mirror also includes architecture-independent (`all`) packages
referenced by that index. Platform versions use the upstream
`3.0.0~git<timestamp>.<commit>-<build>` format and are copied without rewriting.

The daily source has its own public channel, `/daily`, with the new suite at
`/daily/dists/agate`. Existing `/pre-release/dists/bookworm` objects are retained but are no
longer synchronized by this workflow. Local downloads use
`${DEBIAN_MIRROR_WORK_ROOT}/agate/`, and publication state uses
`daily/.mirror/agate/`, so the first Agate publication seeds its indexes
independently of the previous Bookworm publication. The daily report includes
architecture-independent Palette packages when reporting platform versions.
The digest consumer accepts both legacy `~preN` and Agate `~git` versions,
uses Debian version ordering, and tracks additions, removals, and version
changes for both ARM64 and architecture-independent Palette packages.

SDK image consumers must separately select Agate and support the upstream
`~git` version format; changing this mirror does not update their APT settings
or platform resolver.

## Private runner

Use a corporate-network Linux x86_64 runner with these labels:

```text
self-hosted, Linux, X64, apt-mirror
```

Restrict the runner group to `sima-neat/sdk`. The host must resolve and reach
`sw-web.eng.sima.ai`, allow passwordless `sudo` for package installation and
workspace creation, and keep at least 25 GiB free on the persistent volume
before synchronization. The workflow stores incremental mirror state outside
the Actions checkout at:

```text
/var/lib/sima-neat/debian-mirror
```

Set the protected SDK `production` environment variable
`DEBIAN_MIRROR_WORK_ROOT` if the persistent volume is mounted elsewhere.

## Pre-release trust model

This mirror is limited to controlled internal pre-release testing. The private
source is transported over the corporate network using HTTP. The workflow
retains its existing explicitly trusted mirror policy: it disables upstream
Release signature verification while
still verifying that every referenced package exists and matches the size and
SHA256 recorded in the downloaded package indexes.

Clients access the Vulcan mirror through HTTPS and must explicitly mark this
pre-release source as trusted:

```text
deb [trusted=yes] https://debian.neat.sima.ai/daily agate non-free
```

This configuration must not be reused for a production or publicly trusted
package channel. HTTPS protects transport from Vulcan to the client, but the
package-index checks do not establish the upstream publisher's identity.

## Infrastructure prerequisite

The Vulcan `envs/debian-production` publisher policy must allow `daily/*` in
addition to `pre-release/*` before a publishing run. Its CloudFront configuration
should include the daily pool and distribution paths. Apply the companion
Vulcan daily-prefix change before enabling this workflow on `main`.

## First manual run

1. Open **Actions → Sync pre-release Debian mirror → Run workflow**.
2. Select `main`.
3. Leave `publish` disabled for the first run. This downloads and validates
   every referenced package without changing S3.
4. Review the job summary and confirm the package count, byte count, source
   date, and `InRelease` digest.
5. Run it again with `publish` enabled. The persistent mirror makes this run
   incremental.

After rollout, the scheduled run executes every 30 minutes, performs the same
validation, and enables publication automatically. It exits successfully
without uploading when the upstream `InRelease` digest has not changed.

Each changed run compares the validated package indexes with the inventory from
the last successful publication. The Actions summary reports package files
added to the indexes, package files removed from the indexes, and correlated
version changes by package and architecture. It shows up to 50 entries in each
category and records the complete machine-readable inventory and change report
under digest-addressed `.mirror/agate/inventories/` and `.mirror/agate/changes/` S3 keys.
Each run also uploads a three-day, machine-readable GitHub Actions artifact
containing its complete change report, platform version, and publication
provenance. This is the input to the daily reporting workflow.

## Daily change digest

The 🗞️ Slack digest is framed by native divider blocks and includes only the
platform version transition, publication/package totals, and source-report links.
Per-package details remain in the linked reports rather than the Slack digest.

The `Daily pre-release mirror summary` workflow runs once per day on the agent
summary runner using these labels:

```text
self-hosted, Linux, X64, issue-triage
```

It uses read-only GitHub Actions permission to enumerate successful mirror-sync
runs from the previous 24 hours and download their short-lived result artifacts.
It does not assume a Vulcan or AWS role. Scheduled runs post a concise digest to
`neat-sync-mirror-notification`; manual runs default to preview-only and can
replay a bounded window with an explicit UTC `as_of` timestamp.
Manual replay windows are limited to 72 hours to match the repository's maximum
GitHub Actions artifact retention. An historical `as_of` is accepted only when
the entire requested window remains inside that retention period.
Digest windows use `(since, as_of]` boundaries. A publication is assigned by
the later of its mirror publication time and workflow completion time, so a
publication whose result artifact becomes visible just after a cutoff is
reported once in the next window rather than dropped.

Configure the following GitHub settings:

- organization secret `SLACK_BOT_TOKEN`;
- variable `SLACK_MIRROR_NOTIFICATION_CHANNEL_ID` containing the Slack channel
  ID (not its display name).

Package counts, Debian version ordering, grouping, and report rendering use
deterministic Python logic. The workflow does not pass upstream package metadata
to an agent CLI because that would expose persistent-runner read tools and
credentials to prompt injection. The normalized context and rendered digest are
retained as short-lived workflow artifacts for auditing. A future model-assisted
wording step must use a tool-free API boundary. Jenkins correlation is not part
of this initial implementation.

"Removed" means no longer referenced by the published APT indexes. Old package
objects remain in the S3 pool during the initial rollout for safe rollback.

Package downloads use `pool/sha256/<SHA256>/<original-basename>` paths. The
publisher rewrites `Filename` in each Packages index and regenerates compressed
indexes, Release checksums, and by-hash objects after upstream validation. This
allows upstream to rebuild a package under the same version and filename without
overwriting existing public objects. Original upstream paths and checksums stay
in the inventory; reused filenames are reported as content changes. Existing
clients need `apt update` to see the new indexes. An installed package with the
same version is not automatically upgraded; use `apt install --reinstall` after
updating if that rebuilt version is needed. Old pool objects remain available.

Package objects and immutable `by-hash` indexes are uploaded before repository
metadata. On the first publication, all ordinary index paths are also seeded,
including the nested `binary-*/Release` files. The suite-level `Release` is
replaced last and contains `Acquire-By-Hash: yes`, making that single S3 object
the publication boundary. Later runs retain the previous ordinary index paths
so clients holding an older `Release` continue to see a consistent generation.
The suite `Release` object also records the source digest and immutable inventory
key as S3 metadata. The next run uses that metadata as its authoritative change
baseline, so a failure while updating the later convenience manifest cannot
cause the following publication to compare against stale package state.

apt-mirror2 may retrieve only compressed `Packages.gz`, `Packages.xz`, or
`Packages.bz2` indexes. Before publication, the workflow reconstructs logical
`Packages` indexes and verifies their size and checksums when advertised by the
upstream Release metadata. Every supported compressed form is rewritten, even
when Release advertises no uncompressed index. Advertised forms and by-hash
algorithms are published so APT clients can fetch consistent package indexes.

Because the destination `Release` is transformed to describe the binary-only
mirror and enable by-hash, the upstream `InRelease` and `Release.gpg` signatures
are not published. This is consistent with the explicitly trusted pre-release
client configuration above. Old package-pool objects are not deleted by the
initial implementation.

The production CloudFront endpoint allows public HTTPS reads. The S3 bucket
remains private behind CloudFront; clients must use the HTTPS mirror URL.

## No-change behavior

The workflow compares the upstream `InRelease` SHA256 with:

```text
s3://sima-neat-debian-production/daily/.mirror/agate/publication.json
```

An unchanged repository exits successfully without downloading or publishing.
Use the `force` input only when the local mirror must be rebuilt or revalidated.

## Rollback

The production bucket is versioned. To roll back, identify the last known-good
version of `daily/dists/agate/Release` and restore that object last.
The digest-addressed indexes and package-pool objects are immutable and must not
be deleted. Invalidate `/daily/dists/*` after restoration, then verify the
restored index and all referenced package checksums before reopening client
access.

## Daily platform images

The same synchronization job also mirrors Modalix platform images from
`https://artifacts.eng.sima.ai/artifactory/soc-images/elxr/bsp/modalix/` to
`s3://sima-neat-artifacts-production/daily-platform-images/`. For example,
`3.0.0_daily_develop_B1168/` becomes an identically named build directory.
This step runs every 30 minutes even when the Debian repository is unchanged,
and can run after a Debian sync failure. It uses the same `apt-mirror` runner,
production environment, OIDC role, and manual `publish` switch.

The runner’s provisioned `~/.netrc` supplies the login and password for
`artifacts.eng.sima.ai`, with read access to list and download `soc-images`.
No Artifactory GitHub secret is required. The file must be readable by the runner
service account and have owner-only permissions. Both Storage API requests and
image downloads use these credentials over trusted HTTPS. The script
uses the Artifactory Storage API, requires SHA256 metadata, and refuses
redirects. Missing authentication, an empty source listing, checksum errors, or altered
previously published builds fail the step without
replacing the index or pruning old builds.

Directory names matching `3.x.y_daily_<branch>_B<number>`,
`3.x.y_pre-release_master_B<number>`, or `3.x.y_release_master_B<number>` are
eligible, where `x` and `y` are numeric (for example, `3.0.1` and `3.1.0`).
Completed builds are ordered by numeric build number, newest first (with directory
name as a deterministic tie breaker). The latest 21 completed daily/pre-release
builds are kept across all supported versions and both channels;
release-master builds are retained permanently in addition to that window.
Pending uploads do not evict completed builds.
Successfully mirrored builds remain eligible if Artifactory removes them.
Each directory must contain a `.wic`, `.img`, or `.iso` image; WIC/IMG gzip,
xz, and zstd variants are supported. All files in an eligible build directory,
including checksums and supporting assets, are mirrored preserving their paths.
Directories without a supported image or complete checksum metadata remain pending
and require a completed upload or an explicit format update before publication.

A newly discovered build is eligible immediately when every file is at least
30 minutes old according to Artifactory. The mirror uses the newest `created`,
`lastModified`, and (when present) `lastUpdated` timestamp across every image and
supporting file in the recursive inventory, rather than the build directory's
creation time. Recent files wait until that age threshold; future timestamps
also remain pending. This allows old daily builds to sync on the first run.

If a file lacks valid, timezone-aware creation/modification metadata, the mirror
falls back to observing an identical inventory (paths, byte sizes, SHA256 values,
and available file times) at least 30 minutes apart. Observations persist under
`$DEBIAN_MIRROR_WORK_ROOT/daily-image-readiness/`. Changes reset that timer; known
recent/future timestamps still block readiness even when another file's metadata
is unavailable. Preview runs may record observations but never publish.

All selected upstream inventories are checked again after transfer and before
any completion manifests or the index are written. A changed listing defers
publication, leaving the previous index intact. Newer pending build objects are
excluded from old-build retention. Source timestamps are used only for readiness
and verification; the published manifest/index schema remains unchanged.

File age is a quiet-period heuristic, not an upstream completion marker: an upload
that pauses more than 30 minutes can appear complete. If Artifactory gains an
authoritative completion signal, use it in place of this heuristic. Published
builds remain immutable, so later changes fail closed instead of silently
changing consumer-visible contents.

Downloads use disk space for one artifact at a time beneath
`DEBIAN_MIRROR_WORK_ROOT`, with a 1 GiB reserve. Each download must match the
source size and SHA256 before upload. Verified S3 objects are reused on retries;
completed builds have a `manifest.json`. Published build contents are immutable.
The image client uses refreshable GitHub OIDC credentials for the entire phase.
Before its one-hour STS session expires, Botocore requests a fresh GitHub identity
token and assumes the same publisher role again, including between multipart
upload requests. Static credentials exported by the workflow are not used by the
image client. The existing role duration remains unchanged.
OIDC renewal requires the job's existing `id-token: write` permission. Outside
GitHub Actions, the script uses the normal Boto3 credential provider chain.
If renewal fails, the job reports an error; completed S3 files remain reusable
on the next run. The job's 720-minute timeout still bounds the whole workflow.

Without `publish`, the image step previews source metadata and selected builds;
it does not download image bodies, write S3, or delete objects. With `publish`,
it verifies/downloads/uploads files, publishes the index only after all selected
builds succeed, then permanently deletes **all object versions and delete markers**
for older matching daily/pre-release build directories. It also removes abandoned
partial uploads under those older rolling-build directories. Release-master
objects, versions, delete markers, and partial directories are never pruned,
regardless of whether the caller includes them in its retained set. Other major
versions and bucket prefixes are untouched. Multipart uploads are aborted by the SDK
on ordinary transfer failures. Count retention is owned by this workflow, not
Vulcan's generic branch artifact cleanup.

A failed run can temporarily leave more directories than the 21 rolling builds
plus all retained release-master builds in S3. The previous
index remains usable until the new index is published; a failure during pruning
leaves the new index usable and the next successful run retries cleanup.
Consumers should refresh the index when an old selection is no longer available.

### CLI index contract (schema version 1)

Read `s3://sima-neat-artifacts-production/daily-platform-images/index-v2.json`.
The legacy `index.json` exposes only the 3.0.0 daily/pre-release builds that
remain in the shared rolling window, with its original `3.0.0_` prefix.
Use `index-v2.json` for other 3.x versions and pinned releases.
The object is published with JSON content type and `no-cache, max-age=0`.
The index is unchanged on a no-op run and contains:

- `schema_version`: `1`.
- `generated_at`: UTC ISO 8601 publication timestamp.
- `platform`: `modalix`; `version_prefix`: `3.`.
- `bucket`, `prefix`, and `retention_count` (`21` daily/pre-release builds).
- `retention_scope`: `daily-and-pre-release`.
- `pinned_builds`: permanently retained release-master build names.
- `builds`: newest-first array containing up to 21 rolling builds plus every release-master build.
- Each build: `name`, numeric `build_number`, `source_url`, and `files`.
- Each file: relative `path`, S3 `key`, `s3_uri`, byte `size`, and `sha256`.

The same per-build entry is stored at `<build>/manifest.json`. A future sima-cli
selector can display build names and download the selected image via its S3 URI,
then verify its SHA256. No sima-cli behavior is changed by this workflow update.

Run the isolated S3/versioning regression tests with:

```bash
python -m pip install boto3 'moto[s3]' pytest PyYAML
python -m pytest -q tests/sdk/test-daily-platform-images.py
```

## New-version Slack notifications

Each publishing mirror run sends a compact event to the channel configured by
`SLACK_VULCAN_EVENT_CHANNEL_ID`, using the organization `SLACK_BOT_TOKEN` secret.
Make the secret available to the SDK repository and invite the bot to the event
channel. GitHub resolves the channel ID from the organization/repository or
production environment variable. This event is separate from the existing daily
APT package digest and does not use its channel setting.

The message summarizes actual APT package changes between the previous and current
validated inventories, device image build names, and a link to the GitHub Actions
run. It uses a native Slack Block Kit table with Package, Architecture, Removed
versions, and Added versions columns. Version strings wrap within their cells.
Cells exceeding Slack’s 2,000-character limit are truncated with a note directing
readers to the full workflow report; the stored events remain complete for retries.
The table shows up to 99 changes (plus its header), with an overflow count and a
link to the full workflow report for larger runs. It prioritizes entries
with added versions over removal-only entries and sorting each group alphabetically; unchanged retained
versions are omitted. A compact text fallback includes up to five changes for
notifications and accessibility. The workflow table lists removed and added versions instead
of repeating both full histories. Without a previous APT inventory, no package
change notification is sent because no reliable comparison is available. It is sent after publication, so
preview-only runs do not announce images or packages as available. Device image
notifications include only builds with artifacts successfully copied from
Artifactory to Vulcan during that run, after index publication. This also includes
builds copied by an earlier attempt that failed before publishing the index;
they are announced when a retry first publishes them. Existing builds
remain quiet even when notification history is missing or a different branch
runs the workflow. Package changes retain their originating run for retry and
deduplication. Device image versions are announced once per category.

Each daily device image version links to its Jenkins console, using the numeric
`B` suffix (for example, `3.0.0_daily_develop_B1295` links to
`https://jenkins.eng.sima.ai/job/soc-jobs/job/elxr-builder/1295/console`).
The GitHub workflow link is also retained.

### Device image source provenance

Current `manifestChanges.txt` rows identify the operation (`+`, `-`, or `m`),
package, version transition, and source repository URL. Image
change reports use that URL directly; the SDK no longer maintains a separate
package-to-repository or package-to-Jenkins map.

Hashes embedded in Debian versions are resolved in the listed repository.
Build-number-only versions are correlated with the eLxr builder using the
package name recorded by the manifest. For packages assembled from a parent
configuration repository, the reporter can recover the complete timestamped
version from the mirrored Debian index and compare the listed repository's
revision at each package build time. Legacy manifests remain replayable, but
their rows have no repository URL and therefore produce package-level change
descriptions without source comparisons.

When a newly mirrored image contains `manifestChanges.txt`, the workflow writes
the normalized evidence, a bounded Slack overview, and a self-contained HTML
report. The notification posts the overview and uploads the HTML report in its
thread using Slack's external upload API. The Slack app therefore needs both
`chat:write` and `files:write`. A report-generation failure fails the workflow
visibly. The independent base mirror notification still runs. Missing source,
Jenkins, or Codex evidence is identified in generated reports.

When Codex CLI is available, its structured analysis adds an evidence-based
release risk assessment, affected functional areas, concrete QA scenarios, and
guidance for SDK consumers. The Slack overview carries only the highest-value
points; the complete guidance remains in the HTML report. Missing source evidence
must be reported as uncertainty rather than inferred behavior.

The runner needs a Bitbucket-authorized SSH identity, either provisioned on the
runner or supplied through the `BITBUCKET_SSH_PRIVATE_KEY` repository secret.
Use a dedicated CI key with read access to the manifest repositories. A supplied
key is written to an owner-only temporary file and removed after generation.
HTTPS repository URLs from
the manifest are normalized to `https://bitbucket.org` for report links and
converted to `ssh://git@ssh.bitbucket.org/...` for Git operations. Public GitHub
source URLs are fetched over HTTPS and retain GitHub commit links. The workflow loads
Bitbucket Cloud's published host keys into an isolated known-hosts file. Jenkins
build-number provenance additionally requires `JENKINS_USERNAME` (or the legacy
`JENKINS_USER`) as a GitHub variable or secret, plus the `JENKINS_API_TOKEN`
secret, to be available to the production environment. The workflow combines the
system CA bundle with `certs/cato-networks-root-ca.pem` for Jenkins requests
through the corporate TLS inspection gateway. The Cato root fingerprint is
`03:CB:01:60:35:6C:41:5A:E3:7F:B5:75:7C:4F:C6:2A:C1:E0:79:AC:16:28:94:41:5B:FA:A8:B2:7E:BF:D2:B1`;
its chain was verified against the existing macOS corporate trust store.
Certificate and hostname verification remain enabled. Outside the workflow,
`JENKINS_CA_BUNDLE` can select an explicit trusted CA bundle.

For an already-published image, manually dispatch `Sync pre-release Debian
mirror` with `replay_image_build` set to its complete build name, for example
`3.0.0_daily_develop_B1855`. Replay reads the retained manifest from S3,
regenerates the HTML report, and resends only that image notification. It skips
APT and image publication and uses temporary notification state, so it neither
clears nor changes normal scheduled-run deduplication. Replay fails before
posting to Slack if the HTML report was not generated.

Example:

```text
Mirror changes published
APT package changes: 16
Package | Architecture | Removed versions | Added versions
example | arm64        | 1.0              | 2.0
…remaining package rows (up to 99 changes)
Device images: 3.0.0_daily_develop_B1168
GitHub workflow run
```

Notification state and pending events live at
`$DEBIAN_MIRROR_WORK_ROOT/version-notifications/state.json` on the same persistent
runner volume as the mirror cache. Preserve that file across runs; replacing the
runner or clearing the volume resets deduplication. The existing workflow
concurrency group serializes access. A single run normally sends one combined
message; retries spanning multiple detecting runs send one message per original
run so links retain their provenance.

The final notification step runs even if one mirror phase fails. Only published
versions are eligible, including images whose index was published before a
retention failure. Slack errors fail the notification step but leave publication
intact and retain pending events for the next publishing run, including a no-change
run. Events are persisted before sending and acknowledged locally after Slack
success. An ambiguous network failure or a crash after Slack accepts a message
can cause a duplicate on retry; delivery is at least once rather than exactly once.

Regression coverage:

```bash
python -m pytest -q tests/sdk/test-daily-platform-images.py tests/sdk/test-mirror-version-notifications.py
```

## SWUpdate verification certificate

Every scheduled run also fetches the public build-signing certificate from
`http://sw-web.eng.sima.ai/deb/swupdate-signing-cert.pem` and mirrors it at
`https://debian.neat.sima.ai/daily/swupdate-signing-cert.pem` (S3 key
`daily/swupdate-signing-cert.pem`). This uses the existing publisher's `daily/*`
permissions and the distribution's caching-disabled default behavior.

The certificate step runs independently of the APT InRelease change check, so a
signing-key rotation is synchronized even when no packages changed. It validates
that the download contains exactly one parseable PEM certificate, compares its
bytes with S3, and replaces the object only when changed. Downloads or validation
failures preserve the published certificate and fail the step. The existing APT
and image phases can still run. Manual runs without `publish` validate the source
certificate without reading or writing S3. The job summary records the subject,
validity dates, SHA256 certificate fingerprint, and file digest.

On a board with `/data` mounted, fetch the mirrored certificate with:

```bash
curl -fsSL -o /data/swupdate-cert.pem \
  https://debian.neat.sima.ai/daily/swupdate-signing-cert.pem
openssl x509 -in /data/swupdate-cert.pem -noout -subject -fingerprint -sha256
```

Use `/data/swupdate-cert.pem` with SWUpdate's `-k` option. Gate device updates on
time synchronization: without an RTC, a certificate can appear not yet valid
until the device clock is stepped. The mirror validates certificate format but
does not enforce its validity dates, so it can distribute a future-dated rotated
certificate. This is the SiMa build-signing certificate, obtained over the same
corporate HTTP trust boundary as the internal package mirror. A production fleet
must distribute its own trusted verification certificate. No private key is
copied, and this workflow does not install the certificate onto boards.

## Firmware sysroot package availability

After image publication, the workflow checks the internal daily package index
first and the external daily index second for each of the 21 retained image
builds. Matching requires the exact platform release and build number: a 3.0.0
B1371 image requires a `3.0.0~git<timestamp>.<commit>-1371` palette package.
Adjacent builds and other releases do not qualify.

The check covers `simaai-palette-modalix` and the transitive dependency groups
that pin exact versions, including alternatives and `Pre-Depends`. Dependency
versions use Debian equality via `dpkg --compare-versions`, so equivalent spellings
such as `1.0` and `1.0-0` match. Comparator failures produce an unknown observation. It verifies
the index checksum against Release metadata and uses immutable by-hash URLs
when advertised. This is package-index availability,
not a full APT dependency solve, package download verification, or SDK installation
test; unversioned and range-constrained base OS dependencies are outside its scope.

The existing Slack mirror notification includes a 📦 sysroot availability section:
✅ means the matching external package set is available, ⏳ means it is available
internally while external synchronization is pending, ⚠️ means the package set is
missing or incomplete in both indexes, and ❔ means availability could not be checked. If
packages are available internally but absent or incomplete externally, it explains
that users may need to wait for synchronization. Failed requests, inconsistent
snapshots, or unsupported metadata produce an unknown result rather than claiming
packages are missing. Image mirroring continues independently.

Every publishing run rechecks retained images, even when no APT or image changes
were copied. Persistent notification state suppresses unchanged observations and
retries failed Slack sends; a later external-ready observation triggers an update.
The first check seeds notifications for all retained builds. Preview runs do not
publish availability notifications. A `firmware-sysroot-readiness` workflow artifact
retains the observations and dependency gaps for three days.

## Master 3.0 channel

The scheduled workflow also mirrors `deb/pre-release`, suite `agate`, to
`https://debian.neat.sima.ai/pre-release/dists/agate`. It preserves the older
Bookworm indexes. Set `DEBIAN_MIRROR_CHANNEL=pre-release` to preview or publish
this channel with the same script. Its cache and lock live beneath
`$DEBIAN_MIRROR_WORK_ROOT/pre-release`; publication state lives under
`pre-release/.mirror/agate/`. Both APT steps run even if the other fails.
Master synchronization results are uploaded separately and included in immediate
version notifications. The existing daily digest remains scoped to the daily
APT result artifact.

APT retention follows upstream indexes independently of the image retention
window. Before enabling 3.x image discovery in production, apply Vulcan's
`envs/debian-production` publisher policy for
`3.*.*_daily_*_B*` and `3.*.*_pre-release_master_B*` objects. The SDK validates
the full build name before pruning, and an explicit deny protects
release-master objects and versions from publisher deletion.

For a master SDK build, select an exact version such as `3.0.0~pre2254` through
`pre_release_base` in the Docker workflow, or locally:

```bash
SDK_APT_CHANNEL=pre-release BASE_SDK_VERSION=3.0.0~pre2254 ./build.sh
```

Master 3.x uses Agate/Trixie, the complete sysroot replacement path, and
pre-release component versions no newer than the requested build. Floating
3.x selection continues to use develop. A master SDK accepts exact `~preN`
updates within its channel; switching channels requires rebuilding the SDK.
The readiness report checks the anchor and exact dependency pins only. Master
has unpinned dependencies, so this is not evidence of firmware/sysroot package
identity. Images lacking `manifestChanges.txt` still publish and notify, but
source-change reports are skipped rather than inferred from unrelated builds.


## Official release Agate channel

Official release sysroots are published by platform at
`https://repo.sima.ai/elxr/deb/release`. The scheduled Vulcan workflow mirrors
only daily and pre-release packages. The temporary B2479 `debian.neat.sima.ai/release`
mirror has been retired now that the official repository is available.
Release image package-readiness checks use the official repository for the
external observation.

The complete image pool is published at `daily-platform-images/index-v2.json`.
The complete catalog retains unretired release-master builds plus the latest
21 daily/pre-release builds across 3.x. The legacy `index.json` exposes only
the 3.0.0 entries from that rolling window. Automatic pruning never deletes
release-master objects or versions, and the publisher role explicitly denies
deletion of release-master paths.

## Explicit image retirement

Release-master images remain outside rolling retention. An owner-authorized
retirement is recorded in `scripts/retired-platform-images.json`, which excludes
that build from catalog publication and prevents rediscovery from restoring it.
It does not grant deletion privileges or automatically delete release objects;
an operator removes the exact retired prefix separately. B2479 is retired in
favor of B2501. General release-master deletion protection remains in place.
