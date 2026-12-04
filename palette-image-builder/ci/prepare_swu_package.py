#!/usr/bin/env python3
"""Stage only verified public image artifacts for sdk/neat-minimal publication."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

import yaml


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def prepare(workspace, output, source_sha):
    workspace, output = Path(workspace).resolve(), Path(output)
    if not re.fullmatch(r'[0-9a-f]{40}', source_sha):
        raise ValueError('source-sha must be a full Git commit SHA')
    if output.exists() and any(output.iterdir()):
        raise ValueError('output directory must be empty')
    spec = yaml.safe_load((workspace / 'image.yaml').read_text())
    swus = [p for p in (workspace / 'out').glob(f"elxr-{spec['base']}-{spec['target']}-{spec['version']}-*.swu")
            if not p.name.endswith('.unsigned.swu')]
    if len(swus) != 1:
        raise ValueError('expected exactly one current signed SWU')
    swu = swus[0]
    manifest = json.loads(swu.with_suffix('.manifest.json').read_text())
    if any(str(manifest[k]) != str(spec[k]) for k in ('version', 'release')):
        raise ValueError('image manifest does not match the recipe')
    disk_image = swu.with_suffix('.img.gz')
    # Explicit allowlist: never recursively copy out/, keys/, or the workspace.
    inputs = [swu, swu.with_suffix('.manifest.json'), swu.with_suffix('.cdx.json'),
              workspace / 'keys/ca.crt', workspace / 'image.yaml', workspace / 'versions.json',
              workspace / 'overlay/usr/share/pib-example/kernel-source.json', disk_image]
    for path in inputs:
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(workspace):
            raise ValueError(f'expected a regular public artifact: {path.name}')
    # Copy and validate the already generated archive checksum, without changing
    # the bytes/signature of the SWU or trusting a filename alone.
    expected = dict((line.split('  ', 1)[1], line.split('  ', 1)[0])
                    for line in (workspace / 'out/SHA256SUMS').read_text().splitlines())
    for path in [*inputs[:3], disk_image]:
        if checksum(path) != expected.get(path.name):
            raise ValueError(f'checksum mismatch: {path.name}')
    if b'PRIVATE KEY' in inputs[3].read_bytes():
        raise ValueError('CA certificate must not contain a private key')
    output.mkdir(parents=True, exist_ok=True)
    for path in inputs:
        shutil.copyfile(path, output / path.name)
    for path in [*inputs[:3], disk_image]:
        if checksum(output / path.name) != expected.get(path.name):
            raise ValueError(f'staged checksum mismatch: {path.name}')
    # Verify the exact staged archive/CA pair, after copying and before upload.
    subprocess.run(['pib', 'verify', str((output / swu.name).resolve()),
                    '--ca', str((output / 'ca.crt').resolve()),
                    '--manifest', str((output / swu.with_suffix('.manifest.json').name).resolve())],
                   cwd=workspace, check=True)
    # Each variant has a self-contained checksum list: checking a SWU download
    # must not require the separately selected disk image (or vice versa).
    def resources(paths, checksum_name):
        paths = sorted(paths)
        sums = output / checksum_name
        sums.write_text(''.join(f'{checksum(p)}  {p.name}\n' for p in paths))
        return [*paths, sums]

    payloads = resources([output / p.name for p in inputs if p != disk_image], 'SHA256SUMS')
    img_payloads = resources([output / p.name for p in inputs if p != swu], 'SHA256SUMS-img')
    metadata = {
        'name': 'neat-minimal', 'version': str(spec['version']), 'release': source_sha,
        'description': 'Minimal Modalix eLxr image with Neat, PyNeat/pip, sima-cli, Sentinel, Docker Engine and a custom WireGuard kernel',
        'platforms': [{'type': 'board', 'compatible_with': [spec['target']], 'version': str(spec['release'])}],
        'resources': [p.name for p in payloads],
        'resources-checksum': {p.name: checksum(p) for p in payloads},
        'selectable-resources': [],
        'size': {'download': f'{sum(p.stat().st_size for p in payloads) / 2**20:.1f}MB', 'install': '3GB'},
        'installation': {'script': '', 'post-message':
            f'On the DevKit, download {swu.name} and ca.crt from this same build.\n'
            f'On the DevKit: sudo sima-cli update {swu.name} --signing-cert ca.crt --reboot\n'
            'Development image logins: sima / edgeai (console/SSH); root / root (console only).\n'
            'Run locally on a compatible DevKit; this update flow does not require SSH.\n'
            'The CA is unique to this development build; production update trust must be provisioned independently.\n'},
    }
    img_metadata = {
        **metadata,
        'description': 'Neat Minimal compressed disk image for initial Modalix eMMC flashing',
        'platforms': [{'type': 'host', 'os': ['linux', 'mac', 'windows'], 'arch': ['amd64', 'arm64']}],
        'resources': [p.name for p in img_payloads],
        'resources-checksum': {p.name: checksum(p) for p in img_payloads},
        'size': {'download': f'{sum(p.stat().st_size for p in img_payloads) / 2**20:.1f}MB',
                 'install': f'{sum(p.stat().st_size for p in img_payloads) / 2**20:.1f}MB'},
        'installation': {'script': '', 'post-message':
            f'Downloaded {disk_image.name} for Platform {spec["release"]}.\n'
            'Verify this resource set with: shasum -a 256 -c SHA256SUMS-img\n'
            'Keep the .img.gz compressed. Prepare a matching SiMa-provided minimal TFTP archive, including tRoot, in the same image folder.\n'
            'Use sima-cli bootimg --netboot --images <image-folder> to flash the board; Ubuntu/WSL requires sudo.\n'
            'See https://sdk.neat.sima.ai/guides/pib-flashing/ for the initial flashing procedure.\n'
            'Downloading this package does not flash a board.\n'},
    }
    (output / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    (output / 'metadata-img.json').write_text(json.dumps(img_metadata, indent=2) + '\n')
    return metadata


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--source-sha', required=True)
    args = parser.parse_args()
    prepare(args.workspace, args.output_dir, args.source_sha)
