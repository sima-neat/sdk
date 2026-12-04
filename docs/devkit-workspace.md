# DevKit Workspace

The DevKit workspace flow uses NFS. The workspace is shared bi-directionally between the host and the DevKit.

## Start The SDK Container

Start the SDK container and configure the host-side DevKit integration:

```bash
sima-cli sdk setup --devkit 10.0.0.244
```

Then open the SDK shell:

```bash
sima-cli sdk neat
```

## Configure The DevKit Mount

Inside the SDK container, source the setup helper:

```bash
source devkit.sh
```

Setup probes for `/usr/local/sbin/kerrigan-sdk-nfs` on the DevKit before checking
general sudo access. When the helper is available, it mounts the approved CloudEx
host export at `/workspace` using the existing restricted sudo permission. SSH key
setup still runs as the selected DevKit user. Setup leaves sudoers unchanged and
does not install an fstab entry or a watchdog for this session-scoped mount.

Managed pairing also leaves Git trust settings unchanged. If Git reports
`detected dubious ownership` for a host-owned repository on the share, first verify
that you trust that repository. Then, as the DevKit user who runs Git, add an
exception for that repository's exact path, for example:

```bash
git config --global --add safe.directory /workspace/project
```

This is optional for Git operations; NFS mounting and SDK pairing do not require it.

For a control-plane `devices.sdk.connect` connection (including Arthas),
Kerrigan may already have mounted the workspace. Setup reuses it only when a
root-owned, non-writable-by-group/others regular `/etc/fstab` contains a
`# kerrigan-sdk:<id>` marker immediately followed by the expected source and
`/workspace` NFS entry, and the actual NFS/NFS4 mount matches. It accesses the
path with a bounded probe to activate `x-systemd.automount` before inspecting
the NFS entry, allowing stacked autofs and NFS mounts. It does not read the
root-only connection journal, unmount the share, or change sudo permissions.

CloudEx mounts have no matching control-plane marker and continue through the
existing helper. Missing or mismatched mounts also use that helper. Unsafe
fstab permissions, unreadable metadata, failed mount inspection, or a timed-out
workspace probe stop pairing without an unmanaged fallback.

The helper must support `/workspace`, and the CloudEx session must permit the
export. An unusable helper, rejected export or SSH failure stops setup with an
error. Ask the Kerrigan administrator to update or repair the helper if necessary.
Setup does not fall back to granting unrestricted sudo after these errors.

For all DevKits, helper detection retries SSH connection failures and timeouts
once before stopping setup. Only a confirmed absent helper selects the unmanaged
flow. A helper left on a formerly managed device still selects managed behavior;
ask the administrator to properly remove its Kerrigan configuration if the device
is no longer managed.

If the helper is absent, the existing setup flow applies: configure the remote
mount, update `/etc/fstab`, enable a watchdog timer for stale mount recovery, and
set Git `safe.directory`. This flow requires root or general passwordless sudo.

## NEAT Framework Sync

For a Kerrigan-managed DevKit with the NFS helper, pairing leaves Neat/PyNeat
provisioning to Kerrigan's device bundle and skips SDK package synchronization. Mount reuse
does not establish that the packages are present or compatible. Check the
installed Neat/PyNeat versions and operation when validating an Arthas or
CloudEx environment. Missing or incompatible packages require a separate
Kerrigan/Arthas provisioning issue; this mount-reuse path does not install them.

For other DevKits, `devkit.sh` compares the SDK NEAT framework package versions cached under:

```text
${SYSROOT:-/opt/toolchain/aarch64/modalix}/neat-install-packages
```

with the versions installed on the DevKit. If the DevKit is missing NEAT framework packages or has different versions, the SDK copies its cached artifacts to the DevKit and runs the cached installer locally there.

Optional controls:

```bash
DEVKIT_NEAT_SYNC=OFF           # skip NEAT framework version check/sync
DEVKIT_NEAT_SYNC_REQUIRED=ON   # fail setup if NEAT framework sync fails
DEVKIT_NEAT_SYNC_CACHE_DIR=... # override SDK artifact cache directory
```

## Open A DevKit Shell

```bash
dk shell
```

## Deploy A Container To The DevKit

For SDK 3.0 and newer, sima-cli can set up a local container registry while it
connects the SDK to the DevKit. Build and push an ARM64 image from the directory
that contains your Dockerfile:

```bash
docker buildx build \
  --platform linux/arm64 \
  --tag "${SIMA_CONTAINER_REGISTRY}/hello-neat:develop" \
  --push \
  .
```

Then download the image on the connected DevKit and run it:

```bash
dk container deploy hello-neat:develop --detach --name hello-neat --network host
```

The image name does not need the registry address. `dk` replaces the SDK
address with the DevKit address configured by sima-cli. Before starting the
container, it also verifies that the downloaded image is ARM64.

Use `run` when the image is already on the DevKit:

```bash
dk container run hello-neat:develop --rm
```

Arguments before `--` are Docker run options. Arguments after `--` are passed
to the command inside the container:

```bash
dk container run hello-neat:develop --rm -- --help
```

Other useful commands:

```bash
dk container pull hello-neat:develop
dk container images
dk container list
dk container logs hello-neat --follow
dk container stop hello-neat
dk container remove hello-neat
```

Run `dk container help` to show the command summary. If the registry is not
configured, rerun `sima-cli sdk setup --devkit <devkit-ip>` and open a new SDK
shell.

Docker is not installed or changed during ordinary SDK setup. If it is missing
on the DevKit, the first `dk container` command explains the required board
changes and asks whether to install it. The
installer uses the Modalix storage and networking configuration, stores Docker
and containerd data under `/data`, enables the services, and adds the DevKit
user to the `docker` group. It also configures the scoped SDK registry before
retrying the original command. It requires passwordless `sudo` and Internet
access to Docker's Debian repository. For an explicitly approved noninteractive
installation, run:

```bash
dk container setup --yes
```


### Install Docker without the SDK

On an ARM64 Modalix DevKit, the same installer can run
locally without the Palette SDK. Run these commands on the DevKit as your normal
user with sudo access and an Internet connection. Download the installer
maintained in the SDK repository:

```bash
curl --fail --location --output install-devkit-docker.sh \
  https://raw.githubusercontent.com/sima-neat/sdk/main/scripts/install-devkit-docker.sh
bash install-devkit-docker.sh install
```

The standalone `install` mode prompts for your sudo password when needed. The
SDK's `setup` action continues to require noninteractive sudo; both use the same
installation and recovery implementation. The installer preserves existing
Docker configuration, uses `/data` for new Docker/containerd storage, and restores
the eLxr package mirror after package installation. If interrupted, rerun the same
command to resume. Log out and back in to activate Docker group membership, then
verify with `docker info` and `docker run --rm hello-world`.
