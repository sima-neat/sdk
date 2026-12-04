# Neat Minimal

Neat Minimal is both a compact image-customization example and a usable starting
point for working with the Neat Library on Modalix. It includes the Neat C++
runtime, system-Python PyNeat, sima-cli, monitoring, Docker Engine, and a custom kernel with
WireGuard enabled as a module. Compile C++ applications with Palette SDK; this
image runs the resulting applications and does not include the full SDK or a
desktop stack, tutorials, or models.

| Component | Pinned version or configuration |
| --- | --- |
| Platform | 3.0.1, public agate release repository |
| Neat runtime and Python bindings | 0.6.2, release build `b1f9556caec1` |
| sima-cli | 2.1.23 |
| Sentinel | 0.2.0+45ae251879d6 |
| Custom Modalix kernel | `kernel.json` pins the upstream commit; `CONFIG_WIREGUARD=m` |
| Docker Engine and CLI | `docker.io` and `docker-cli`; dependencies include `containerd` and `runc` |
| WireGuard userspace | `wireguard-tools` from the authenticated release repositories |

`versions.json` records immutable runtime artifact URLs and SHA-256 checksums,
including Python wheels. APT-resolved package versions, including NumPy and
wireguard-tools and Docker, are recorded in the output manifest. Neat requires Platform
3.0.1; the example Dockerfile selects that platform for both image assembly and
kernel package builds. It uses the same public agate repository and board
configuration without bypassing Neat's platform check.

## 1. Prepare the builder and project

Install [PIB](../../../docs/palette-image-builder.md). From the SDK repository,
select a qualified PIB engine; use its digest instead of a moving tag when
retaining an exact toolchain:

```bash
export PIB_BASE_IMAGE=ghcr.io/sima-neat/palette-image-builder-develop:latest
docker build --build-arg "PIB_BASE_IMAGE=$PIB_BASE_IMAGE" \
  -f palette-image-builder/examples/neat-minimal/Dockerfile \
  -t palette-image-builder:neat-minimal palette-image-builder
export PIB_IMAGE=palette-image-builder:neat-minimal
pib init my-neat-image --example neat-minimal
cd my-neat-image
pib keys init --cn 'My Company Development'
pib keys fit
mkdir -p ../secure
chmod 700 ../secure
mv keys/ca.key ../secure/
```

Keep the CA private key offline and retain the same CA for later updates to your
own images. The project is `base: minimal` and does not select a desktop flavor.

## 2. Build the custom kernel

`prepare-kernel.py` creates a self-contained bare Git repository from the pinned source
and commits only `CONFIG_WIREGUARD=m` in the Modalix defconfig. Its output commit
is reproducible. A bare repository avoids case-only filename collisions on
macOS and can be mounted read-only by the normal PIB launcher.

```bash
python3 prepare-kernel.py ../neat-kernel.git
export PIB_KERNEL_SRC="$(cd ../neat-kernel.git && pwd)"
export PIB_PACKAGE_VOLUME=pib-package-neat-minimal
pib doctor
pib package -p linux
```

The helper fetches only the commit pinned in `kernel.json` and its full file tree,
without earlier history or unrelated branches and tags. Git progress is shown in
CI logs. The shallow repository has all objects needed for the build and does not
need network access to retrieve missing files. Optionally pass
`--source /path/to/a/kernel/clone` to fetch from an existing local repository
instead of the network. Existing destinations are refused.

The helper writes `overlay/usr/share/pib-example/kernel-source.json` with the
upstream and resulting custom commits. Keep it with the image manifest; it is
also installed into the image and published with CI artifacts. The source keeps
the release's kernel name, version, FIT packaging, and UAPI. Kconfig selects the
required crypto dependencies. WireGuard is part of the kernel Debian package;
no separate module recipe or palette module rebuild is required.

## 3. Prepare Neat packages and assemble the image

```bash
docker run --rm --entrypoint python3 -v "$PWD:/workspace" -w /workspace \
  "$PIB_IMAGE" /workspace/prepare.py
pib sign-debs
pib verify-debs
pib build --sign
pib verify
```

Preparation verifies the Neat platform manifest and all locked artifacts, creates
the sima-cli, PyNeat, Sentinel, and example packages, and allocates 3 GiB per rootfs
slot in a 7 GiB A/B disk image. It requires the custom kernel from step 2.
The image hook checks `CONFIG_WIREGUARD=m` before assembly completes.

PyNeat is installed into `/usr/lib/python3/dist-packages` with system NumPy.
sima-cli and its locked wheels are installed offline into `/opt/pib-example/venv`.
Sentinel is enabled at boot. The summary service reports installed versions and
commands for using Neat; it does not start inference or configure a VPN tunnel.

Outputs include the signed `.swu`, compressed disk image, SBOM, package manifest,
and checksums. Increase `version` in `image.yaml` for subsequent images. CI builds
this same kernel and image and inspects the signed rootfs and boot payloads.

## 4. Update locally on the DevKit

Download the matching SWU, CA, and checksums on the DevKit through the approved
artifact channel, or deliver them using your provisioning process. From the local
console or an authorized on-device update agent, verify the checksums, then run:

```bash
SWU=/path/to/your-image.swu
sudo sima-cli update "$SWU" --signing-cert /path/to/ca.crt --dryrun
sudo sima-cli update "$SWU" --signing-cert /path/to/ca.crt --reboot
```

The [Neat Minimal topic](../../../docs/palette-image-builder-neat-minimal.md)
explains the complete on-device flow and development versus production trust.
An SWU updates a compatible running device; blank or incompatible devices need
the platform provisioning/recovery procedure.

## 5. Check the runtime and WireGuard

After booting the image on a compatible development board, run locally:

```bash
sima-cli --version
python3 -c 'import pyneat; print(pyneat)'
python3 -m pip --version
systemctl status simaai-sentinel
sudo docker info
sudo docker run --rm hello-world
uname -r
modinfo wireguard
sudo modprobe wireguard
wg --version
sudo ip link add wg-pib-test type wireguard
sudo wg show wg-pib-test
sudo ip link delete wg-pib-test
```

Use an unused interface name. Module loading and interface creation are separate
from peer configuration, routing, and end-to-end VPN traffic qualification.

Docker and containerd start automatically after `/data` is mounted. Docker uses
`overlay2` with `/data/docker` on the ext4 data partition, rather than the
OverlayFS root; containerd stores its state in `/data/containerd`. Image layers,
containers, and volumes use data-partition space. The `hello-world` check needs
registry connectivity and tests an ARM64 container on the board. Use `sudo` for
Docker; the example does not add `sima` to the Docker group or expose a TCP API.
CI validates packaged binaries, configuration, enabled services, and kernel
features; it does not replace a board boot and container networking test.

## Production deployment

The example uses development signing keys, the `sima / edgeai` console/SSH
login, and the `root / root` console/SSH login. Root SSH also accepts authorized
keys so Kerrigan can enroll and manage the board. Existing writable-overlay
settings can override those defaults. This is not a production security profile.
For production appliances, disable SSH services and socket activation when remote
shell access is not required, remove both example passwords and the SSH policy, and
retain an authorized recovery path. Provision the production update CA
independently before deployment. A new CA distributed beside each CI sample is a
development convenience, not an independent production trust root.

Artifact inspection verifies packaging and signatures. It does not qualify
physical boot, module loading, inference, telemetry, or VPN traffic on a DevKit.

## Download the published disk image

The default `sdk/neat-minimal` metadata downloads the signed SWU for updates.
Use `-t img` on a host to select `metadata-img.json` and download the compressed
disk image for initial eMMC flashing:

```bash
sima-cli neat download sdk/neat-minimal -t img \
  --install-dir neat-minimal-img
cd neat-minimal-img
shasum -a 256 -c SHA256SUMS-img
```

Keep the disk image compressed and obtain the matching SiMa TFTP recovery bundle
separately. See [Initial Board Flashing](../../../docs/palette-image-builder-flashing.md).
Each metadata variant has its own checksum list, so SWU verification does not
require downloading the disk image.
