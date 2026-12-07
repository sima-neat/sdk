#!/usr/bin/env python3
"""Check exact firmware platform package sets in internal and external indexes.

This checks the palette anchor and its exact-version dependency closure. It is
not an APT solver or a verification of package payloads or unversioned base OS
requirements. Index bytes are checked against Release metadata for consistency;
this is not signature authentication of the internal HTTP repository.
"""
import argparse
import gzip
import hashlib
import json
import re
import runpy
import subprocess
from functools import lru_cache
from pathlib import Path
from urllib.request import Request, urlopen

INTERNAL = 'http://sw-web.eng.sima.ai/deb/daily'
EXTERNAL = 'https://debian.neat.sima.ai/daily'
INDEX = 'non-free/binary-arm64/Packages.gz'
ANCHOR = 'simaai-palette-modalix'
LIMIT = 128 * 1024 * 1024
BUILD_MODEL = runpy.run_path(str(Path(__file__).with_name('platform-builds.py')))
IMAGE = BUILD_MODEL['BUILD']
RELATION = re.compile(r'([a-z0-9][a-z0-9+.-]*)(?::(?:any|native|arm64))?\s*(?:\((<<|<=|=|>=|>>)\s*([^()\s]+)\))?\Z')


def fetch(url):
    with urlopen(Request(url, headers={'Cache-Control': 'no-cache'}), timeout=45) as response:
        data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError('Index exceeds size limit')
    return data


def paragraphs(text):
    records = []
    for block in text.strip().split('\n\n'):
        fields = {}
        last = None
        for line in block.splitlines():
            if line.startswith((' ', '\t')) and last:
                fields[last] += ' ' + line.strip()
            else:
                last, value = line.split(':', 1)
                fields[last] = value.strip()
        records.append(fields)
    return records


def read_index(base, get=fetch):
    release = get(base + '/dists/agate/Release').decode()
    sha_lines = release.split('SHA256:\n', 1)[1].split('\n')
    expected = None
    for line in sha_lines:
        if not line.startswith(' '):
            break
        digest, size, path = line.split()
        if path == INDEX:
            expected = digest, int(size)
    if expected is None:
        raise ValueError('Release does not advertise the ARM64 index')
    index_path = INDEX
    if 'Acquire-By-Hash: yes' in release.splitlines():
        index_path = INDEX.rsplit('/', 1)[0] + '/by-hash/SHA256/' + expected[0]
    compressed = get(base + '/dists/agate/' + index_path)
    if (hashlib.sha256(compressed).hexdigest(), len(compressed)) != expected:
        raise ValueError('Repository index changed during check')
    import io
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        payload = stream.read(LIMIT + 1)
    if len(payload) > LIMIT:
        raise ValueError('Expanded index exceeds size limit')
    records = paragraphs(payload.decode())
    if not records or not all({'Package', 'Version', 'Architecture'} <= p.keys() for p in records):
        raise ValueError('Invalid package index')
    return [p for p in records if p['Architecture'] in ('arm64', 'all')]


@lru_cache(maxsize=4096)
def versions_equal(candidate, required):
    if candidate == required:
        return True
    try:
        result = subprocess.run(
            ['dpkg', '--compare-versions', candidate, 'eq', required],
            capture_output=True, timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError('Debian version comparison failed') from exc
    if result.returncode not in (0, 1):
        raise ValueError('Debian version comparison failed')
    return result.returncode == 0


def available(records, image):
    match = IMAGE.fullmatch(image)
    if not match:
        return {'status': 'unknown', 'reason': 'Unrecognized firmware version'}
    release, build = match['release'], match['number']
    channel = BUILD_MODEL['channel'](image)
    version_re = re.compile(re.escape(release) + r'~git[0-9]+\.[A-Za-z0-9]+-' + re.escape(build) + r'\Z')
    if channel == 'pre-release':
        version_re = re.compile(re.escape(f'{release}~pre{build}') + r'\Z')
    if channel == 'release':
        version_re = re.compile(re.escape(release) + r'\Z')
    anchors = [p for p in records if p['Package'] == ANCHOR and version_re.fullmatch(p['Version'])]
    if not anchors:
        return {'status': 'missing', 'reason': 'Exact release/build palette package is absent'}
    by_name = {}
    for package in records:
        by_name.setdefault(package['Package'], []).append(package)

    def gaps(package, visiting):
        key = package['Package'], package['Version']
        if key in visiting:
            return []
        visiting = visiting | {key}
        missing = []
        for field in ('Pre-Depends', 'Depends'):
            for group in filter(None, package.get(field, '').split(',')):
                alternatives = [RELATION.fullmatch(part.strip()) for part in group.split('|')]
                if not all(alternatives):
                    raise ValueError('Unsupported dependency syntax')
                # Only exact pins define the vendor cohort. General base OS
                # constraints require a full SDK APT solve, outside this check.
                if any(item[2] != '=' for item in alternatives):
                    continue
                choices = (p for item in alternatives for p in by_name.get(item[1], [])
                           if versions_equal(p['Version'], item[3]))
                if not any(not gaps(p, visiting) for p in choices):
                    missing.append(group.strip())
        return missing

    failures = []
    for anchor in anchors:
        missing = gaps(anchor, set())
        if not missing:
            return {'status': 'available', 'version': anchor['Version']}
        failures.extend(missing)
    return {'status': 'incomplete', 'reason': 'Exact-version dependency chain is incomplete',
            'missing_dependencies': sorted(set(failures))}


def check(images, reader=read_index):
    results = {name: {'image': name} for name in images}
    # Keep both observations independent: external can still be ready if the
    # internal service is unavailable or has already pruned an older build.
    cache = {}
    for name, item in results.items():
        try:
            channel = BUILD_MODEL['channel'](name)
        except ValueError:
            item.update({label: {'status': 'unknown', 'reason': 'Unrecognized firmware version'} for label in ('internal', 'external')})
            continue
        for label, base in (('internal', INTERNAL), ('external', EXTERNAL)):
            url = base.rsplit('/', 1)[0] + '/' + channel
            if channel == 'release' and label == 'external':
                url = 'https://repo.sima.ai/elxr/deb/release'
            if url not in cache:
                try:
                    cache[url] = reader(url)
                except Exception:
                    cache[url] = None
            if cache[url] is None:
                item[label] = {'status': 'unknown', 'reason': 'Repository could not be checked'}
                continue
            try:
                item[label] = available(cache[url], name)
            except ValueError:
                item[label] = {'status': 'unknown', 'reason': 'Package metadata or Debian version comparison could not be evaluated'}
    return {'schema_version': 1, 'scope': 'anchor-and-exact-dependency-index-availability',
            'builds': list(results.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image-report', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    args.report.unlink(missing_ok=True)
    if not args.image_report.exists():
        print(f'No image report at {args.image_report}; no published image results to check', flush=True)
        return
    images = json.loads(args.image_report.read_text())
    if images.get('result') != 'Published':
        return
    report = check(images['versions'])
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
