# Minimal Neat image example

CI publishes this example and its public trust material as `sdk/neat-minimal`.
System `pip` is included through Debian's `python3-pip` package.

A minimal eLxr/Modalix image with software installed before first boot:

| Component | Pinned version |
| --- | --- |
| Platform | 3.0.1 (public agate release repository) |
| Neat runtime and Python bindings | 0.6.2, release build `b1f9556caec1` |
| sima-cli | 2.1.23 |
| Sentinel | 0.2.0+45ae251879d6 |

`versions.json` records immutable artifact URLs and SHA-256 checksums, including
all downloaded Python wheels. System NumPy is resolved through Debian APT and
recorded in the output package manifest. `image.yaml` selects the minimal flavor and exact Debian
package versions. The Neat runtime pulls its required platform libraries;
this is not a desktop/Palette image. Neat development tools, tutorials, models,
and the SDK container are not included. The kernels development package is a
required dependency of the released runner/scheduler packages.

Neat 0.6.2 declares Platform 3.0.1 compatibility. The example Dockerfile derives
a local builder targeting that platform from the PIB engine container. It uses
the same public agate repository and board configuration; it does not bypass
Neat's platform check or require a different pasha engine version.

From the SDK repository, with the [PIB launcher](../../../docs/palette-image-builder.md)
installed and a suitable PIB base image available:

```bash
# Choose the PIB engine image to extend. A locally built image also works.
export PIB_BASE_IMAGE=ghcr.io/sima-neat/palette-image-builder-develop:latest
docker build --build-arg "PIB_BASE_IMAGE=$PIB_BASE_IMAGE" \
  -f palette-image-builder/examples/neat-minimal/Dockerfile \
  -t palette-image-builder:neat-minimal palette-image-builder
export PIB_IMAGE=palette-image-builder:neat-minimal
pib init my-example --example neat-minimal
cd my-example
pib keys init --cn 'My Company Development'
mkdir -p ../secure
chmod 700 ../secure
mv keys/ca.key ../secure/
# Download/check locked inputs and construct the local Debian packages.
# No hardware service is started by this preparation step.
docker run --rm --entrypoint python3 -v "$PWD:/workspace" \
  "$PIB_IMAGE" /workspace/prepare.py
pib sign-debs
pib build --sign
pib verify
```

`prepare.py` verifies Neat's platform manifest and each downloaded artifact,
builds the sima-cli, system PyNeat, and Sentinel packages, and sets the minimal rootfs
capacity to 3 GiB per slot (7 GiB initial A/B disk image). The `pib-neat-minimal` Debian package installs `/usr/bin/pib-neat-minimal`.
At startup, its summary service reports the installed platform, Neat/PyNeat,
Python/pip, sima-cli, and Sentinel versions. It also prints commands for running
applications and inspecting board monitoring. It does not start inference.
The configuration overlay remains available for customization.

The verified PyNeat wheel is packaged as `python3-pyneat` and installed into
`/usr/lib/python3/dist-packages`, with system NumPy supplied by APT. The
post-install hook installs sima-cli and its locked wheels offline into
`/opt/pib-example/venv`, checks both distribution versions, imports `pyneat`
using `/usr/bin/python3`, and enables Sentinel for first boot. It records the platform version separately
from the four-part SWU image version. The lock file and Neat manifest ship under
`/usr/share/pib-example/` for provenance. On the device:

```bash
sima-cli --version
python3 -c 'import pyneat; print(pyneat)'
python3 -m pip --version
simaai-sentinel --version
systemctl status simaai-sentinel
```

Expected outputs include `out/*.swu`, `out/*.img.gz`, an SBOM, a package manifest,
and checksums. CI derives this example builder, runs the same preparation/build,
and inspects the signed SWU's actual rootfs for the pinned packages, Python
metadata, Sentinel binary checksum, service enablement, and trusted CA.

This example uses development signing keys and configures `sima` with the
password `edgeai` for console and SSH login. The root password stays locked;
root SSH login is disabled. The password is set by the source-controlled
post-install hook, and SSH policy is in the example overlay. A normal SWU retains
the writable overlay, so an existing `/etc/shadow` or SSH configuration there
can override image defaults. If all login access is lost, use the platform
recovery/provisioning path; an SSH-based update still requires a working login.
Artifact generation and container checks do not qualify physical boot, telemetry,
inference, or update installation. Increment `version` in `image.yaml` for later
builds to preserve prior outputs and satisfy the update version policy.
