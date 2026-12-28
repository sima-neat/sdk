#!/usr/bin/env python3
"""Fetch release-specific build artifacts; verify bytes before exposing them."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import urllib.request


def fetch(manifest, destination, release):
    data = json.loads(Path(manifest).read_text())
    if data['platform_release'] != release:
        raise ValueError(f'artifact release {data["platform_release"]} != platform {release}')
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for artifact in data['artifacts']:
        name, url, expected = (artifact[k] for k in ('filename', 'url', 'sha256'))
        if Path(name).name != name or not name or not url.startswith('https://'):
            raise ValueError(f'invalid artifact name or URL: {name}')
        if not re.fullmatch('[0-9a-f]{64}', expected):
            raise ValueError(f'invalid sha256: {name}')
        digest = hashlib.sha256()
        # A failed download/hash check never leaves an installable output file.
        with tempfile.TemporaryDirectory(dir=destination) as staging:
            partial = Path(staging) / name
            with urllib.request.urlopen(url, timeout=60) as source, partial.open('wb') as output:
                while chunk := source.read(1024 * 1024):
                    digest.update(chunk)
                    output.write(chunk)
            if digest.hexdigest() != expected:
                raise ValueError(f'sha256 mismatch: {name}')
            os.replace(partial, destination / name)
        print(f'Verified {name}: {expected}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', metavar='DIR', required=True)
    parser.add_argument('--release', required=True)
    args = parser.parse_args()
    fetch(Path(__file__).with_name('artifacts.json'), args.destination, args.release)
