#!/usr/bin/env python3
"""Run inside the PIB container before signing the example's local debs."""
import concurrent.futures
import hashlib
import json
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile

ws = Path.cwd()
# Neat Minimal includes a custom kernel; do not quietly assemble the stock kernel.
kernel_debs = list((ws / 'custom-debs').glob('linux-image-*.deb'))
record = ws / 'overlay/usr/share/pib-example/kernel-source.json'
if len(kernel_debs) != 1 or not record.is_file():
    raise SystemExit('Build the pinned kernel first: python3 prepare-kernel.py ../kernel.git; '
                     'set PIB_KERNEL_SRC, then run pib keys fit and pib package -p linux')
maintainer = subprocess.check_output(['dpkg-deb', '-f', str(kernel_debs[0]), 'Maintainer'], text=True)
if not maintainer.startswith('PIB local build'):
    raise SystemExit('Neat Minimal requires the custom kernel built by pib package')
lock = json.loads((ws / 'versions.json').read_text())
if Path('/etc/pib-release').read_text().strip() != lock['platform']:
    raise SystemExit('Use the example Dockerfile: Neat requires Platform ' + lock['platform'])
cache = ws / 'downloads'
cache.mkdir(exist_ok=True)
artifacts = lock['neat']['artifacts'] + lock['sentinel']['artifacts'] + lock['python_wheels']

def download(a):
    path = cache / a['file']
    if not path.exists():
        print('Downloading ' + a['file'], flush=True)
        with urllib.request.urlopen(a['url'], timeout=120) as source, path.with_suffix(path.suffix + '.part').open('wb') as target:
            shutil.copyfileobj(source, target)
        path.with_suffix(path.suffix + '.part').replace(path)
    with path.open('rb') as source:
        checksum = hashlib.file_digest(source, 'sha256').hexdigest()
    if checksum != a['sha256']:
        raise SystemExit('Checksum mismatch: ' + str(path))

with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
    list(pool.map(download, artifacts))
manifest = json.loads((cache / 'manifest.json').read_text())
if manifest['platform-version'] != lock['platform']:
    raise SystemExit('Neat manifest platform does not match versions.json')
debs = ws / 'custom-debs'
debs.mkdir(exist_ok=True)
for a in lock['neat']['artifacts']:
    if a['file'].endswith('.deb'):
        src = cache / a['file']
        version = subprocess.check_output(['dpkg-deb', '-f', str(src), 'Version'], text=True).strip()
        if version != lock['neat']['version']:
            raise SystemExit('Unexpected Neat component version: ' + str(src))
        shutil.copy2(src, debs / src.name)

def package(root, name, version, depends=''):
    control = root / 'DEBIAN/control'
    control.parent.mkdir(parents=True, exist_ok=True)
    control.write_text(f'Package: {name}\nVersion: {version}\nArchitecture: arm64\n'
        'Maintainer: PIB Example <example@example.invalid>\nSection: misc\nPriority: optional\n'
        + (f'Depends: {depends}\n' if depends else '')
        + f'Description: Pinned {name} for the minimal Neat PIB example\n')
    subprocess.run(['dpkg-deb', '--root-owner-group', '--build', str(root), str(debs / f'{name}_{version}_arm64.deb')], check=True)

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp) / 'sentinel'
    binary = root / 'usr/local/bin/simaai-sentinel'
    binary.parent.mkdir(parents=True)
    shutil.copy2(cache / 'simaai-sentinel', binary)
    binary.chmod(0o755)
    unit = root / 'usr/lib/systemd/system/simaai-sentinel.service'
    unit.parent.mkdir(parents=True)
    shutil.copy2(cache / unit.name, unit)
    package(root, 'simaai-sentinel', lock['sentinel']['version'], 'libc6, libgcc-s1')
    root = Path(tmp) / 'pyneat'
    site = root / 'usr/lib/python3/dist-packages'
    site.mkdir(parents=True)
    wheel = next(cache / a['file'] for a in lock['neat']['artifacts'] if a['file'].startswith('pyneat-'))
    # This verified CPython wheel has no scripts or .data relocation entries.
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.startswith('/') or '..' in Path(name).parts or '.data' in name:
                raise SystemExit('Unsupported wheel entry: ' + name)
        archive.extractall(site)
    package(root, 'python3-pyneat', lock['neat']['version'],
            'python3 (>= 3.13~), python3 (<< 3.14), python3-numpy (>= 2.1), sima-neat (= ' + lock['neat']['version'] + ')')
    root = Path(tmp) / 'cli'
    wheels = root / 'usr/share/pib-example/wheels'
    wheels.mkdir(parents=True)
    for a in artifacts:
        if a['file'].endswith('.whl') and not a['file'].startswith('pyneat-'):
            shutil.copy2(cache / a['file'], wheels / a['file'])
    shutil.copy2(ws / 'versions.json', wheels.parent / 'versions.json')
    shutil.copy2(cache / 'manifest.json', wheels.parent / 'neat-manifest.json')
    package(root, 'sima-cli', lock['sima_cli']['version'], 'python3-venv, ca-certificates, python3-pyneat (= ' + lock['neat']['version'] + ')')
subprocess.run(['dpkg-deb', '--root-owner-group', '--build', 'package-root', 'custom-debs/pib-neat-minimal_1.0.0_all.deb'], check=True)
# More capacity for the runtime and Python dependencies, without selecting palette/desktop.
params = ws / 'configs/images/image-params.yaml'
text = params.read_text()
for key, value in [('rootfs_minimal', '3G'), ('size_a_minimal', '4G'), ('size_ab_minimal', '7G')]:
    text, count = re.subn(r'^' + key + r': .*$', key + ': ' + value, text, flags=re.M)
    if count != 1:
        raise SystemExit('Missing/duplicate image parameter: ' + key)
params.write_text(text)
print('Prepared Neat Minimal with its custom WireGuard kernel. Run pib sign-debs next.')
