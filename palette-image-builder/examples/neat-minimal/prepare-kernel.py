#!/usr/bin/env python3
"""Create a self-contained bare kernel repository with the example's config change.

No working-tree checkout: works on case-insensitive macOS filesystems too.
Fetch only the pinned commit and its full tree, without downloading its history.
An existing clone can seed --source to avoid another network download.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

RECIPE = Path(__file__).with_name('kernel.json')


def prepare(destination, source=None, recipe=RECIPE):
    spec = json.loads(Path(recipe).read_text())
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError(f'{destination} exists; choose a new kernel repository directory')
    source = source or spec['repository']
    if not Path(source).is_dir() and not re.fullmatch(r'https://[A-Za-z0-9.-]+/[A-Za-z0-9._/-]+', source):
        raise ValueError('source must be a local repository or a public HTTPS URL without credentials')
    base = spec['commit']
    # Keep every tree/blob needed offline by sbp, but none of the kernel history.
    # Fetch by object ID so a moving default branch cannot change the input.
    subprocess.run(['git', 'init', '--bare', str(destination)], check=True)
    subprocess.run(['git', '-C', str(destination), 'fetch', '--depth=1', '--no-tags',
                    '--progress', source, base], check=True)

    def git(*args, data=None, env=None):
        return subprocess.run(['git', '-C', str(destination), *args], input=data,
                              capture_output=True, text=True, check=True, env=env).stdout.strip()

    git('cat-file', '-e', base + '^{commit}')
    text = subprocess.check_output(['git', '-C', str(destination), 'show', f"{base}:{spec['config']}"], text=True)
    symbol, value = spec['symbol'], spec['value']
    lines = [line for line in text.splitlines() if not re.fullmatch(rf'{symbol}=.*|# {symbol} is not set', line)]
    updated = '\n'.join([*lines, f'{symbol}={value}']) + '\n'
    # Stable commit identity: same upstream commit + config recipe gives the same output commit.
    timestamp = str(int(git('show', '-s', '--format=%ct', base)) + 1) + ' +0000'
    env = dict(os.environ, GIT_AUTHOR_NAME='PIB WireGuard Example', GIT_AUTHOR_EMAIL='pib-example@localhost',
               GIT_COMMITTER_NAME='PIB WireGuard Example', GIT_COMMITTER_EMAIL='pib-example@localhost',
               GIT_AUTHOR_DATE=timestamp, GIT_COMMITTER_DATE=timestamp)
    with tempfile.TemporaryDirectory() as tmp:
        env['GIT_INDEX_FILE'] = str(Path(tmp) / 'index')
        git('read-tree', base, env=env)
        blob = git('hash-object', '-w', '--stdin', data=updated, env=env)
        git('update-index', '--add', '--cacheinfo', f"100644,{blob},{spec['config']}", env=env)
        tree = git('write-tree', env=env)
        commit = git('-c', 'commit.gpgsign=false', 'commit-tree', tree, '-p', base,
                     data='Enable WireGuard as a module for the PIB Neat Minimal example\n', env=env)
    git('update-ref', 'refs/heads/' + spec['branch'], commit)
    git('symbolic-ref', 'HEAD', 'refs/heads/' + spec['branch'])
    record = {**spec, 'custom_commit': commit}
    (destination / 'pib-wireguard.json').write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps(record, indent=2))
    print(f'Kernel source ready: export PIB_KERNEL_SRC={destination}')
    return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--source', help='optional existing kernel clone, or public HTTPS repository')
    parser.add_argument('--record', type=Path, default=Path('overlay/usr/share/pib-example/kernel-source.json'))
    args = parser.parse_args()
    if not Path('image.yaml').is_file():
        parser.error('run from the Neat Minimal project directory')
    record = prepare(args.destination, args.source)
    args.record.parent.mkdir(parents=True, exist_ok=True)
    args.record.write_text(json.dumps(record, indent=2) + '\n')
