#!/usr/bin/env python3
"""Disposable, branch-scoped S3 caches containing only kernel source or ccache files."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from urllib.parse import quote


def run(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def unpack(archive, target):
    # Validate the entire archive before extracting: no links, devices or traversal.
    with tarfile.open(archive) as tar:
        members = tar.getmembers()
        if len(members) > 300_000 or sum(member.size for member in members) > 8 * 1024**3:
            raise ValueError('cache archive exceeds extraction limits')
        for member in members:
            path = PurePosixPath(member.name.replace("\\", "/"))
            if path.name.casefold() in {'ccache.conf', 'ccache.conf.tmp'}:
                raise ValueError('cache archive contains compiler-cache configuration')
            if (PureWindowsPath(member.name).drive or path.is_absolute() or '..' in path.parts or
                    not (member.isfile() or member.isdir())):
                raise ValueError('unsafe cache archive member: ' + member.name)
        tar.extractall(target, members=members, filter='data')


def validate_source(path, recipe):
    spec = json.loads(Path(recipe).read_text())
    # A restored Git repository must never run hooks or borrow external objects.
    if (path / 'objects/info/alternates').exists():
        raise ValueError('source cache borrows external Git objects')
    for item in ('hooks', 'config'):
        if (path / item).exists():
            raise ValueError('source cache contains Git configuration or hooks')
    run('git', '-C', path, 'fsck', '--full', '--no-reflogs', stdout=subprocess.DEVNULL)
    run('git', '-C', path, 'cat-file', '-e', spec['commit'] + '^{commit}')


def archive_tree(source, destination, kind):
    with tarfile.open(destination, 'w') as tar:
        paths = sorted(Path(source).rglob('*'))
        for path in paths:
            relative = path.relative_to(source)
            if kind == 'source' and relative.parts[0] not in {'objects', 'refs', 'HEAD', 'shallow'}:
                continue
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ValueError('cache contains a non-regular file: ' + str(relative))
            # ccache configuration is local policy, never an input restored from S3.
            if kind == 'compiler' and path.name in {'ccache.conf', 'ccache.conf.tmp'}:
                continue
            tar.add(path, arcname=str(relative), recursive=False)


def transfer(args):
    started = time.monotonic()
    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    spec = json.loads(args.recipe.read_text())
    source_key = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
    compiler_key = hashlib.sha256((source_key + args.identity.read_text()).encode()).hexdigest()
    branch = hashlib.sha256(args.ref.encode()).hexdigest()
    ref_name = args.ref.removeprefix('refs/heads/').removeprefix('refs/tags/')
    prefix = f'{args.namespace}/{quote(ref_name, safe="")}/_pib-cache/v1'
    legacy_prefix = f'{args.namespace}/_pib-cache/v1/{branch}'
    result = {'operation': args.operation, 'source': 'miss', 'compiler': 'miss'}
    for kind, key in [('source', source_key), ('compiler', compiler_key)]:
        target = root / kind
        object_key = f'{prefix}/{kind}/{key}.tar'
        try:
            with tempfile.TemporaryDirectory(dir=root) as temp:
                temp = Path(temp)
                archive = temp / 'cache.tar'
                if args.operation == 'restore':
                    try:
                        response = run('aws', 's3api', 'get-object', '--bucket', args.bucket,
                                       '--key', object_key, archive, capture_output=True, text=True)
                    except subprocess.CalledProcessError:
                        # Migrate the first benchmark's layout; all writes use the branch
                        # artifact layout so ordinary Vulcan retention can manage them.
                        legacy_key = f'{legacy_prefix}/{kind}/{key}.tar'
                        response = run('aws', 's3api', 'get-object', '--bucket', args.bucket,
                                       '--key', legacy_key, archive, capture_output=True, text=True)
                    metadata = json.loads(response.stdout).get('Metadata', {})
                    if metadata.get('sha256') != digest(archive):
                        raise ValueError('cache checksum mismatch')
                    unpack(archive, temp / 'data')
                    if kind == 'source':
                        validate_source(temp / 'data', args.recipe)
                    if target.exists():
                        shutil.rmtree(target)
                    shutil.move(str(temp / 'data'), target)
                    result[kind] = 'hit'
                else:
                    if not target.is_dir() or not any(target.iterdir()):
                        continue
                    if kind == 'source':
                        # Cache the output Git objects, never its config/hooks/FIT keys.
                        archive_tree(target, archive, kind)
                        unpack(archive, temp / 'data')
                        validate_source(temp / 'data', args.recipe)
                    else:
                        archive_tree(target, archive, kind)
                    command = ['aws', 's3', 'cp', str(archive), f's3://{args.bucket}/{object_key}',
                               '--only-show-errors', '--sse', 'aws:kms',
                               '--metadata', 'sha256=' + digest(archive)]
                    if args.kms_key:
                        command += ['--sse-kms-key-id', args.kms_key]
                    run(*command)
                    result[kind] = 'saved'
        except (subprocess.CalledProcessError, OSError, ValueError, tarfile.TarError) as exc:
            # Cache errors affect speed only. The build must still qualify from scratch.
            result[kind] = 'miss' if args.operation == 'restore' else 'save-failed'
            print(f'::warning::PIB {kind} cache {args.operation}: {type(exc).__name__}', flush=True)
            if args.operation == 'restore' and target.exists():
                shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
    result['seconds'] = round(time.monotonic() - started, 2)
    print('PIB_S3_CACHE ' + json.dumps(result, sort_keys=True), flush=True)
    (root / (args.operation + '.json')).write_text(json.dumps(result, indent=2) + '\n')
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a') as stream:
            stream.write('\n### PIB S3 cache\n\n```json\n' + json.dumps(result, indent=2) + '\n```\n')
    if args.operation == 'restore' and result['source'] == 'hit':
        with open(os.environ['GITHUB_ENV'], 'a') as stream:
            stream.write('PIB_KERNEL_SEED=' + str(root / 'source') + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['restore', 'save'])
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--recipe', type=Path, required=True)
    parser.add_argument('--identity', type=Path, required=True)
    parser.add_argument('--bucket', required=True)
    parser.add_argument('--namespace', required=True)
    parser.add_argument('--ref', required=True)
    parser.add_argument('--kms-key', default='')
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]*', args.namespace):
        parser.error('invalid repository namespace')
    if os.environ.get('GITHUB_EVENT_NAME') == 'pull_request':
        parser.error('PR events must not access the publishing cache')
    transfer(args)


if __name__ == '__main__':
    main()
