#!/bin/sh
set -eu
root=$1
# The installed kernel defines the release; do not duplicate its version here.
set -- "$root"/boot/config-*
if [ "$#" -ne 1 ] || [ ! -f "$1" ] || ! grep -qx 'CONFIG_WIREGUARD=m' "$1"; then
    echo 'Neat Minimal requires its custom CONFIG_WIREGUARD=m kernel; follow prepare-kernel.py and pib package.' >&2
    exit 1
fi
test -s "$root/usr/share/pib-example/kernel-source.json"
# Explicit development-image logins: sima/edgeai and root/root (console and SSH).
printf '%s\n' 'sima:$6$pibNeatExample$fKrd7/roa4S6ToXQDhXa8yQRU1fHdaTTzoOyhhFkMsGSWThCV.rWVW1R71vlF5D6UwVygqvispE3MNYdGiDYZ0' | chroot "$root" chpasswd -e
printf '%s\n' 'root:$6$pibNeatRootDev$9wzRiurj9rrMSGiLC8uix7ywUFIZt0bj9WfTcOtb63/m817YAZesOJN.aoUM5FQzT5VLMb8duydhD0i9k9ZtX1' | chroot "$root" chpasswd -e
systemctl --root="$root" enable ssh.service
# Execute in the target so venv launchers contain their final device paths.
chroot "$root" python3 -m venv /opt/pib-example/venv
chroot "$root" sh -c '/opt/pib-example/venv/bin/python -m pip install --no-index --no-deps /usr/share/pib-example/wheels/*.whl'
chroot "$root" /opt/pib-example/venv/bin/python -m pip check
ln -s /opt/pib-example/venv/bin/sima-cli "$root/usr/local/bin/sima-cli"
# Check installed identities, the Python API, and shared-library resolution now.
chroot "$root" ldconfig
chroot "$root" /opt/pib-example/venv/bin/python -c '
import importlib.metadata as m, json
p=json.load(open("/usr/share/pib-example/versions.json"))
assert m.version("sima-cli") == p["sima_cli"]["version"]

'
chroot "$root" python3 -c '
import pyneat, importlib.metadata as m, json
p=json.load(open("/usr/share/pib-example/versions.json"))
assert m.version("pyneat") == p["neat"]["version"]
print("System PyNeat", m.version("pyneat"))
'
chroot "$root" python3 -m pip --version
chroot "$root" simaai-sentinel --version
# Validate binaries/config without starting daemons in the build container.
chroot "$root" docker --version
chroot "$root" dockerd --validate --config-file=/etc/docker/daemon.json
chroot "$root" containerd --version
chroot "$root" runc --version
systemctl --root="$root" enable docker.service containerd.service
# Distinguish platform compatibility from the four-part SWU/image version.
platform=$(chroot "$root" /opt/pib-example/venv/bin/python -c 'import json; print(json.load(open("/usr/share/pib-example/versions.json"))["platform"])')
sed -i "s/^DISTRO_VERSION = .*/DISTRO_VERSION = $platform/" "$root/etc/buildinfo"
systemctl --root="$root" enable pib-example.service simaai-sentinel.service
install -d -m 0775 "$root/var/lib/simaai-sentinel/runs"
chroot "$root" chown -R root:sima /var/lib/simaai-sentinel
printf 'PIB example post-install hook\n' > "$root/etc/pib-example-build"
