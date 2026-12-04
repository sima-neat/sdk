"""Exercise cache integrity, safe extraction and real Git object restoration offline."""
import argparse
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('kernel_cache', Path(__file__).resolve().parents[1] / 'ci/kernel_cache.py')
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)


class KernelCache(unittest.TestCase):
    def test_source_and_compiler_round_trip_excludes_signing_material(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'cache/source'
            compiler = root / 'cache/compiler'
            compiler.mkdir(parents=True)
            (compiler / 'object').write_bytes(b'cached compilation')
            (compiler / 'ccache.conf').write_text('sloppiness = time_macros')
            (compiler / 'statistics.json').write_text('{"cache_hit": 123}')
            subprocess.run(['git', 'init', '-q', str(source)], check=True)
            subprocess.run(['git', '-C', str(source), '-c', 'user.name=Test', '-c', 'user.email=test@localhost',
                            'commit', '--allow-empty', '-qm', 'source'], check=True)
            # Convert a normal fixture repo to the bare layout used by PIB.
            git = source / '.git'
            for item in git.iterdir():
                item.rename(source / item.name)
            git.rmdir()
            commit = subprocess.check_output(['git', '--git-dir', str(source), 'rev-parse', 'HEAD'], text=True).strip()
            (source / 'fit-signing.key').write_text('never persist')
            recipe = root / 'kernel.json'
            recipe.write_text(json.dumps({'commit': commit}))
            identity = root / 'identity'
            identity.write_text('compiler version and config')
            args = argparse.Namespace(operation='save', root=root / 'cache', recipe=recipe,
                                      identity=identity, namespace='sdk', ref='refs/heads/test',
                                      bucket='fixture', kms_key='key')
            objects = {}
            downloads = []
            real_run = cache.run

            def aws(*command, **kwargs):
                if command[0] != 'aws':
                    return real_run(*command, **kwargs)
                command = list(map(str, command))
                if command[1:3] == ['s3', 'cp']:
                    data = Path(command[3]).read_bytes()
                    checksum = command[command.index('--metadata') + 1].split('=', 1)[1]
                    objects[command[4].split('fixture/', 1)[1]] = (data, checksum)
                    return subprocess.CompletedProcess(command, 0)
                key = command[command.index('--key') + 1]
                downloads.append(key)
                if key not in objects:
                    raise subprocess.CalledProcessError(1, command, stderr='NoSuchKey')
                data, checksum = objects[key]
                Path(command[-1]).write_bytes(data)
                return subprocess.CompletedProcess(command, 0, json.dumps({'Metadata': {'sha256': checksum}}))

            with patch.object(cache, 'run', side_effect=aws):
                cache.transfer(args)
                self.assertEqual(len(objects), 2)
                self.assertTrue(all(k.startswith('sdk/test/_pib-cache/v1/') for k in objects))
                for data, _ in objects.values():
                    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                        names = tar.getnames()
                        self.assertNotIn('fit-signing.key', names)
                        self.assertNotIn('config', names)
                        self.assertNotIn('ccache.conf', names)
                        self.assertNotIn('statistics.json', names)
                args.operation = 'restore'
                args.root = root / 'restored'
                with patch.dict(os.environ, {'GITHUB_ENV': str(root / 'env')}):
                    cache.transfer(args)
                result = json.loads((args.root / 'restore.json').read_text())
                self.assertEqual((result['source'], result['compiler']), ('hit', 'hit'))
                self.assertEqual((args.root / 'compiler/object').read_bytes(), b'cached compilation')
                # Damaged content cannot become a compiler-cache hit.
                key = next(k for k in objects if '/compiler/' in k)
                objects[key] = (b'corrupted', objects[key][1])
                with patch.dict(os.environ, {'GITHUB_ENV': str(root / 'env')}):
                    cache.transfer(args)
                self.assertEqual(json.loads((args.root / 'restore.json').read_text())['compiler'], 'miss')
                self.assertEqual(list((args.root / 'compiler').iterdir()), [])
                objects.clear()
                downloads.clear()
                with patch.dict(os.environ, {'GITHUB_ENV': str(root / 'env')}):
                    cache.transfer(args)
                self.assertEqual(len(downloads), 2)
                self.assertTrue(all(k.startswith('sdk/test/_pib-cache/v1/') for k in downloads))
                self.assertEqual(json.loads((args.root / 'restore.json').read_text())['source'], 'miss')

    def test_restore_rejects_compiler_configuration_before_extracting_any_files(self):
        for name in ('ccache.conf', './ccache.conf', 'nested/ccache.conf',
                     'CCACHE.CONF', 'nested/ccache.conf.tmp'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                archive = root / 'input.tar'
                with tarfile.open(archive, 'w') as tar:
                    safe = tarfile.TarInfo('cached-object')
                    safe.size = 1
                    tar.addfile(safe, io.BytesIO(b'x'))
                    data = b'prefix_command = /untrusted-command\ncompiler_check = /untrusted-command\n'
                    config = tarfile.TarInfo(name)
                    config.size = len(data)
                    tar.addfile(config, io.BytesIO(data))
                with self.assertRaisesRegex(ValueError, 'compiler-cache configuration'):
                    cache.unpack(archive, root / 'unpacked')
                self.assertFalse((root / 'unpacked').exists())

    def test_archive_rejects_traversal_and_links_before_extraction(self):
        for name, kind in [('../escape', tarfile.REGTYPE), ('/escape', tarfile.REGTYPE),
                           ('C:/escape', tarfile.REGTYPE), ('..\\escape', tarfile.REGTYPE),
                           ('link', tarfile.SYMTYPE), ('hardlink', tarfile.LNKTYPE)]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                archive = root / 'input.tar'
                with tarfile.open(archive, 'w') as tar:
                    safe = tarfile.TarInfo('safe')
                    safe.size = 1
                    tar.addfile(safe, io.BytesIO(b'x'))
                    member = tarfile.TarInfo(name)
                    member.type = kind
                    member.linkname = '/outside'
                    tar.addfile(member)
                with self.assertRaises(ValueError):
                    cache.unpack(archive, root / 'unpacked')
                self.assertFalse((root / 'unpacked').exists())


if __name__ == '__main__':
    unittest.main()
