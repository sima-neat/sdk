#!/usr/bin/env python3
"""Inspect Neat Minimal and compare its WireGuard module with the custom kernel package.

Run in the PIB container with the project at /workspace. Does not load a module or contact a board.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile


def inspect(workspace, output):
    ws = Path(workspace)
    def run(*args, **kwargs):
        return subprocess.run(list(map(str, args)), check=True, capture_output=True, **kwargs).stdout
    sha = lambda data: hashlib.sha256(data).hexdigest()
    swus = [p for p in (ws / 'out').glob('*.swu') if not p.name.endswith('.unsigned.swu')]
    if len(swus) != 1:
        raise ValueError('Use a project with one signed SWU in out/')
    swu = swus[0]
    manifest = json.loads(swu.with_suffix('.manifest.json').read_text())
    debs = list((ws / 'custom-debs').glob('linux-image-*.deb'))
    if len(debs) != 1:
        raise ValueError('Expected one custom kernel Debian package')
    kernel_package = run('dpkg-deb', '-f', debs[0], 'Package').decode().strip()
    if not kernel_package.startswith('linux-image-') or kernel_package == 'linux-image-':
        raise ValueError('Expected a versioned custom kernel package')
    release = kernel_package.removeprefix('linux-image-')
    required = [kernel_package, 'wireguard-tools', 'sima-neat', 'python3-pyneat', 'sima-cli', 'simaai-sentinel']
    packages = {name: next(p for p in manifest['packages'] if p['name'] == name) for name in required}
    if packages[required[0]]['origin'] != 'customer':
        raise ValueError('The SWU did not install the custom kernel')
    forbidden = {'task-xfce-desktop', 'chromium', 'firefox-esr', 'wireguard-dkms'}
    if forbidden & {p['name'] for p in manifest['packages']}:
        raise ValueError('The minimal variant contains desktop packages or an alternate WireGuard module provider')
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # Large reads keep inspection fast with macOS Docker workspace mounts.
        shutil.copyfile(swu, tmp / 'input.swu')
        with (tmp / 'input.swu').open('rb') as source:
            run('cpio', '-id', '--quiet', '--no-absolute-filenames', 'rootfs.ext4.gz', 'boot.vfat.gz', cwd=tmp, stdin=source)
        for stem in ('rootfs.ext4', 'boot.vfat'):
            with gzip.open(tmp / (stem + '.gz'), 'rb') as source, (tmp / stem).open('wb') as target:
                shutil.copyfileobj(source, target)
        def read(path):
            return run('debugfs', '-R', 'cat ' + path, tmp / 'rootfs.ext4')
        run('dpkg-deb', '-x', debs[0], tmp / 'kernel')
        config = (tmp / 'kernel/boot' / ('config-' + release)).read_text()
        if 'CONFIG_WIREGUARD=m\n' not in config:
            raise ValueError('The built kernel did not enable WireGuard as a module')
        # Check actual generated Kconfig values, including implied defaults.
        docker_features = ('CGROUPS', 'MEMCG', 'CGROUP_PIDS', 'CGROUP_BPF', 'CPUSETS',
                           'NAMESPACES', 'UTS_NS', 'IPC_NS', 'USER_NS', 'PID_NS', 'NET_NS',
                           'SECCOMP', 'SECCOMP_FILTER', 'POSIX_MQUEUE', 'VETH', 'BRIDGE',
                           'BRIDGE_NETFILTER', 'OVERLAY_FS', 'NF_CONNTRACK', 'NF_NAT',
                           'NF_TABLES', 'NFT_COMPAT', 'IP_NF_FILTER', 'IP_NF_NAT',
                           'IP_NF_TARGET_MASQUERADE', 'NETFILTER_XT_MATCH_ADDRTYPE',
                           'NETFILTER_XT_MATCH_CONNTRACK')
        enabled = {line.split('=', 1)[0] for line in config.splitlines()
                   if line.endswith(('=y', '=m'))}
        missing = [name for name in docker_features if 'CONFIG_' + name not in enabled]
        if missing:
            raise ValueError('Kernel lacks Docker features: ' + ', '.join(missing))
        module = next((tmp / 'kernel').rglob('wireguard.ko*'))
        relative = str(module.relative_to(tmp / 'kernel'))
        candidates = ['/' + relative, '/usr/' + relative] if relative.startswith('lib/') else ['/' + relative]
        if not any(read(path) == module.read_bytes() for path in candidates):
            raise ValueError('The rootfs WireGuard module differs from the custom kernel package')
        dependencies = [name for name in run('modinfo', '-F', 'depends', module).decode().strip().split(',') if name]
        available = {p.name.split('.ko', 1)[0].replace('-', '_'): p for p in (tmp / 'kernel').rglob('*.ko*')}
        for name in dependencies:
            dependency = available[name.replace('-', '_')]
            rel = str(dependency.relative_to(tmp / 'kernel'))
            paths = ['/' + rel, '/usr/' + rel] if rel.startswith('lib/') else ['/' + rel]
            if not any(read(path) == dependency.read_bytes() for path in paths):
                raise ValueError('Missing or mismatched WireGuard dependency: ' + name)
        vermagic = run('modinfo', '-F', 'vermagic', module).decode().strip()
        if not vermagic.startswith(release + ' '):
            raise ValueError('Wrong WireGuard module kernel release: ' + vermagic)
        fit = (tmp / 'kernel/boot/fitImage').read_bytes()
        from pib import cli
        modulus = run('openssl', 'x509', '-in', ws / 'keys/fit-signing.crt', '-noout', '-modulus').decode().strip().split('=', 1)[1]
        cli.fit_check(fit, {bytes.fromhex(modulus): ('pib', 65537)})
        if read('/boot/fitImage') != fit:
            raise ValueError('The rootfs FIT differs from the custom kernel package')
        run('mcopy', '-i', tmp / 'boot.vfat', '::/fitImage', tmp / 'boot-fitImage')
        if (tmp / 'boot-fitImage').read_bytes() != fit:
            raise ValueError('The boot payload FIT differs from the custom kernel package')
        if not read('/usr/bin/wg').startswith(b'\x7fELF'):
            raise ValueError('The WireGuard userspace executable is missing')
        record = json.loads(read('/usr/share/pib-example/kernel-source.json'))
        if record != json.loads((ws / 'overlay/usr/share/pib-example/kernel-source.json').read_text()):
            raise ValueError('Kernel source provenance did not reach the rootfs')
        report = {'swu': swu.name, 'swu_bytes': swu.stat().st_size, 'version': manifest['version'],
                  'packages': packages, 'kernel_record': record, 'wireguard_config': 'm',
                  'wireguard_module': relative, 'wireguard_vermagic': vermagic, 'wireguard_dependencies': dependencies,
                  'docker_kernel_features': list(docker_features), 'docker_runtime_tested': False,
                  'wireguard_module_sha256': sha(module.read_bytes()), 'fit_sha256': sha(fit),
                  'module_matches_custom_package': True, 'rootfs_and_boot_fit_match_custom_package': True,
                  'desktop_packages_absent': True, 'fit_signature_verified': True, 'hardware_boot_tested': False, 'vpn_traffic_tested': False}
        Path(output).write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps(report, indent=2))
        return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', default='/workspace')
    parser.add_argument('--output', default='/workspace/kernel-verification.json')
    args = parser.parse_args()
    inspect(args.workspace, args.output)
