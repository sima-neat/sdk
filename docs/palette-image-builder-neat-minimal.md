# Neat Minimal

Neat Minimal is both a compact reference image for customizing Modalix systems and a usable development image for the Neat Library. It provides a ready-to-run Neat C++ runtime, system-Python PyNeat bindings, sima-cli, and Sentinel monitoring, so developers can start working with Neat without assembling those components themselves.

## What is included

The image includes the WireGuard kernel module (`wireguard.ko`) and the `wireguard-tools` userspace package.

This minimal eLxr image targets Platform 3.0.1 and includes Neat/PyNeat 0.6.2, sima-cli 2.1.23, pinned Sentinel, system pip, and Docker Engine. The [source recipe](../palette-image-builder/examples/neat-minimal/README.md) records the version and artifact locks. CI (continuous integration) publishes the signed SWU (software update package), matching public `ca.crt`, package manifest, SBOM (software bill of materials), recipe/version lock, checksums, and download metadata as `sdk/neat-minimal`. Private signing keys are discarded.

## Download on the DevKit

Run the download and update commands **on the DevKit**, using its local console or an authorized on-device update agent. A host computer and SSH (Secure Shell) are not required for this update flow. The device must already run a compatible Modalix eLxr image and have sima-cli available. Initial provisioning of a blank or incompatible board uses the platform provisioning procedure.

These commands download the latest successfully qualified Neat Minimal image published from `main`.

```bash
sima-cli neat download sdk/neat-minimal --install-dir neat-minimal
```

## Verify and install on the DevKit

Keep the SWU and `ca.crt` from the same publication. In the download directory, verify the checksums and replace `downloaded-image.swu` with the exact downloaded filename. The first update command previews the operation; the second applies it locally and reboots after successful installation.

```bash
cd neat-minimal
sha256sum -c SHA256SUMS
SWU=downloaded-image.swu
sudo sima-cli update "$SWU" --signing-cert ca.crt --dryrun
sudo sima-cli update "$SWU" --signing-cert ca.crt --reboot
```

After reboot, check the local slot state and the installed runtime on the DevKit:

```bash
sudo sima-cli update --inspect
uname -r
sima-cli --version
python3 -c 'import pyneat; print(pyneat)'
systemctl is-active simaai-sentinel
```

## Run containers on the DevKit

Docker Engine, its CLI, containerd, and runc are preinstalled. Docker and
containerd start after the ext4 `/data` partition is mounted. Docker uses
`overlay2` and stores images, containers, and volumes in `/data/docker`;
containerd uses `/data/containerd`. Container storage consumes data-partition
space and is separate from the OverlayFS root filesystem.

```bash
sudo docker info
sudo docker run --rm hello-world
```

The test needs registry connectivity. Use ARM64 container images. Run Docker
with `sudo`; the image does not grant the `sima` user Docker group access or
expose the daemon over TCP. CI checks the packaged binaries, configuration,
services, and kernel features. Booting and running containers on a board remains
a separate hardware validation step.

## Production deployment and SSH

The published example is a **development image**, with the shared `sima / edgeai` console/SSH login and a shared `root / root` console/SSH login. Root SSH also accepts authorized keys so Kerrigan can enroll and manage the board. Existing writable-overlay settings can override these defaults. These development credentials and SSH settings are not a production security profile.

For production appliances, prefer device-initiated, authenticated update retrieval and local signature verification. Disable SSH services and socket activation in the production image when remote shell access is not required, remove the example SSH policy and both shared passwords, and retain an authorized commissioning/recovery path. If remote administration is required, define and harden that access explicitly.

Provision the production update CA (certificate authority) independently before deployment and retain it across normal updates. Each CI sample has a new CA: downloading a replacement CA beside the SWU is a development convenience, not an independently established production trust root. Checksums do not replace signature validation against a trusted CA. An on-device update flow reduces the need for inbound management access; it does not by itself qualify the image as secure.

Container artifact checks do not establish physical boot, inference, or update qualification. For custom builds, follow the [Neat Minimal recipe](../palette-image-builder/examples/neat-minimal/README.md).

## Download the disk image on a host

For initial eMMC flashing, use `-t img` to download the compressed disk image on your host. This selects `metadata-img.json`; the default package continues to download the SWU. The commands below verify the disk-image resource set on Ubuntu or macOS.

```bash
sima-cli neat download sdk/neat-minimal -t img \
  --install-dir neat-minimal-img
cd neat-minimal-img
shasum -a 256 -c SHA256SUMS-img
```

Keep the `.img.gz` compressed. Download the matching SiMa TFTP archive separately and follow [Initial Board Flashing](palette-image-builder-flashing.md). Downloading the package does not flash the board.

## Custom kernel with WireGuard

Neat Minimal includes a pinned custom Modalix kernel with `CONFIG_WIREGUARD=m` and the `wireguard-tools` package. This is part of the main example, alongside the pinned Neat inputs. Follow the [Neat Minimal build recipe](../palette-image-builder/examples/neat-minimal/README.md) to prepare the kernel source, build the kernel packages, and assemble the signed image. The source commits are recorded in `kernel-source.json`. On the DevKit, check `modinfo wireguard`, load it with `sudo modprobe wireguard`, and check `wg --version`. Peer keys, routes, and tunnel services require separate configuration; the image does not start a tunnel automatically.


The kernel package contains the `wireguard.ko` module.