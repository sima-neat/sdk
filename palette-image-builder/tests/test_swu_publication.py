"""Publication boundaries: matching public artifacts and disposable identities."""
import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('prepare_swu_package', ROOT / 'ci/prepare_swu_package.py')
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


class SWUPublication(unittest.TestCase):
    def workspace(self, root):
        root.mkdir()
        (root / 'out').mkdir()
        (root / 'keys').mkdir()
        (root / 'image.yaml').write_text('base: minimal\ntarget: modalix\nrelease: 3.0.1\nversion: 3.0.1.5\n')
        (root / 'versions.json').write_text('{}\n')
        record = root / 'overlay/usr/share/pib-example/kernel-source.json'
        record.parent.mkdir(parents=True)
        record.write_text('{"custom_commit": "fixture"}\n')
        (root / 'keys/ca.crt').write_text('public CA fixture\n')
        (root / 'keys/swu-signing.key').write_text('PRIVATE KEY MUST NOT BE PUBLISHED')
        stem = 'elxr-minimal-modalix-3.0.1.5-agate-arm64'
        files = {stem + '.swu': 'signed SWU fixture', stem + '.manifest.json': json.dumps({'version': '3.0.1.5', 'release': '3.0.1'}),
                 stem + '.cdx.json': '{}', stem + '.img.gz': 'compressed disk image fixture'}
        for name, content in files.items():
            (root / 'out' / name).write_text(content)
        (root / 'out/SHA256SUMS').write_text(''.join(f'{package.checksum(root / "out" / name)}  {name}\n' for name in files))
        (root / 'out' / (stem + '.unsigned.swu')).write_text('not for publication')
        (root / 'out/accidental.secret.asc').write_text('private fixture')
        return root

    def test_only_verified_public_allowlist_is_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = self.workspace(root / 'workspace')
            out = root / 'public'
            with patch.object(package.subprocess, 'run') as verify:
                metadata = package.prepare(ws, out, 'a' * 40)
            self.assertEqual(metadata['name'], 'neat-minimal')
            self.assertEqual(len(list(out.iterdir())), 12)
            img = json.loads((out / 'metadata-img.json').read_text())
            self.assertEqual(set(metadata['resources']) | set(img['resources']) | {'metadata.json', 'metadata-img.json'},
                             {p.name for p in out.iterdir()})
            disk = next((ws / 'out').glob('*.img.gz')).name
            swu = next(p.name for p in (ws / 'out').glob('*.swu') if not p.name.endswith('.unsigned.swu'))
            self.assertIn(disk, img['resources'])
            self.assertNotIn(disk, metadata['resources'])
            self.assertNotIn(swu, img['resources'])
            self.assertEqual(img['installation']['script'], '')
            self.assertIn('--netboot --images', img['installation']['post-message'])
            self.assertEqual(img['platforms'][0]['type'], 'host')
            for name, digest in img['resources-checksum'].items():
                self.assertEqual(digest, package.checksum(out / name))
            for line in (out / 'SHA256SUMS-img').read_text().splitlines():
                digest, name = line.split('  ', 1)
                self.assertIn(name, img['resources'])
                self.assertNotIn(name, {swu, 'SHA256SUMS'})
                self.assertEqual(digest, package.checksum(out / name))
            self.assertNotIn('swu-signing.key', metadata['resources'])
            self.assertNotIn('accidental.secret.asc', metadata['resources'])
            self.assertFalse(any(p.name.endswith('.unsigned.swu') for p in out.iterdir()))
            self.assertEqual(verify.call_args.kwargs['cwd'], ws.resolve())
            self.assertIn(str((out / 'ca.crt').resolve()), verify.call_args.args[0])
            for name, digest in metadata['resources-checksum'].items():
                self.assertEqual(digest, package.checksum(out / name))
            for line in (out / 'SHA256SUMS').read_text().splitlines():
                digest, name = line.split('  ', 1)
                self.assertEqual(digest, package.checksum(out / name))
            self.assertIn('--signing-cert ca.crt', metadata['installation']['post-message'])
            self.assertIn('On the DevKit: sudo sima-cli update', metadata['installation']['post-message'])
            self.assertNotIn('--ip', metadata['installation']['post-message'])
            self.assertIn('production update trust', metadata['installation']['post-message'])

    def test_corruption_and_ca_verification_failure_block_metadata(self):
        for corruption in (True, False):
            with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                ws = self.workspace(root / 'workspace')
                out = root / 'public'
                if corruption:
                    next((ws / 'out').glob('*.cdx.json')).write_text('changed')
                with patch.object(package.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, ['pib', 'verify'])):
                    with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                        package.prepare(ws, out, 'a' * 40)
                self.assertFalse((out / 'metadata.json').exists())

    def test_disk_corruption_during_copy_blocks_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = self.workspace(root / 'workspace')
            out = root / 'public'
            copy = shutil.copyfile
            def corrupt_copy(source, destination):
                copy(source, destination)
                if source.name.endswith('.img.gz'):
                    destination.write_text('corrupted during copy')
            with patch.object(package.shutil, 'copyfile', side_effect=corrupt_copy), \
                    self.assertRaisesRegex(ValueError, 'staged checksum mismatch'):
                package.prepare(ws, out, 'a' * 40)
            self.assertFalse((out / 'metadata-img.json').exists())

    def test_invalid_disk_image_blocks_both_metadata_variants(self):
        for invalid in ('missing', 'symlink', 'corrupt'):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                ws = self.workspace(root / 'workspace')
                disk = next((ws / 'out').glob('*.img.gz'))
                if invalid == 'missing':
                    disk.unlink()
                elif invalid == 'symlink':
                    disk.unlink()
                    disk.symlink_to(ws / 'keys/swu-signing.key')
                else:
                    disk.write_text('corrupt')
                out = root / 'public'
                with patch.object(package.subprocess, 'run') as verify, self.assertRaises(ValueError):
                    package.prepare(ws, out, 'a' * 40)
                verify.assert_not_called()
                self.assertFalse((out / 'metadata.json').exists())
                self.assertFalse((out / 'metadata-img.json').exists())

    def test_smoke_exit_trap_removes_keys_when_build_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source'
            for name in ('tests', 'ci', 'host', 'examples/custom-image'):
                (source / name).mkdir(parents=True)
            shutil.copyfile(ROOT / 'tests/smoke.sh', source / 'tests/smoke.sh')
            shutil.copyfile(ROOT / 'ci/cleanup-signing-material.sh', source / 'ci/cleanup-signing-material.sh')
            (source / 'examples/custom-image/image.yaml').write_text('fixture\n')
            fake = source / 'host/pib'
            fake.write_text("""#!/bin/bash
set -eu
case "$1" in
 doctor) ;;
 init) mkdir -p workspace/keys; printf 'fixture\\n' > workspace/image.yaml ;;
 keys) touch keys/ca.key keys/swu-signing.key keys/debs-signing.secret.asc keys/swu-signing.crt keys/ca.crt ;;
 shell) exit 42 ;;
esac
""")
            fake.chmod(0o755)
            output = root / 'output'
            result = subprocess.run(['bash', str(source / 'tests/smoke.sh')],
                env={**os.environ, 'PIB_IMAGE': 'fixture', 'PIB_TEST_OUTPUT': str(output), 'PIB_EXAMPLE': 'custom-image'},
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 42, result.stderr)
            self.assertEqual({p.name for p in (output / 'workspace/keys').iterdir()}, {'ca.crt'})
            self.assertFalse(list((output / 'secure').iterdir()))

    def test_cleanup_after_failure_keeps_public_ca_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            (output / '.pib-smoke-owner').write_text('current-run\n')
            keys = output / 'workspace/keys'
            secure = output / 'secure'
            keys.mkdir(parents=True)
            secure.mkdir()
            for name in ('ca.key', 'swu-signing.key', 'debs-signing.secret.asc', 'swu-signing.crt', 'ca.crt', 'debs-signing.asc'):
                (keys / name).touch()
            (secure / 'ca.key').touch()
            cleanup = ['bash', str(ROOT / 'ci/cleanup-signing-material.sh'), '--owner', 'current-run', str(output)]
            subprocess.run(cleanup, check=True)
            self.assertEqual({p.name for p in keys.iterdir()}, {'ca.crt', 'debs-signing.asc'})
            self.assertFalse(list(secure.iterdir()))
            # Idempotent when Actions runs cleanup again after the shell trap.
            subprocess.run(cleanup, check=True)

    def test_rejected_smoke_run_preserves_existing_keys(self):
        # No Docker needed: existing output must be refused before doctor/init.
        for example in ('invalid-example', 'custom-image', 'neat-minimal'):
            with self.subTest(example=example), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp)
                sentinels = {
                    output / 'secure/ca.key': b'previous CA key\x00unchanged\n',
                    output / 'workspace/keys/swu-signing.key': b'previous leaf key\n',
                }
                for path, data in sentinels.items():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                (output / '.pib-smoke-owner').write_text('previous-run\n')
                result = subprocess.run(['bash', str(ROOT / 'tests/smoke.sh')],
                    env={**os.environ, 'PIB_IMAGE': 'must-not-run', 'PIB_TEST_OUTPUT': str(output),
                         'PIB_EXAMPLE': example, 'PIB_SMOKE_OWNER': 'current-run'},
                    capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('Unknown PIB_EXAMPLE' if example == 'invalid-example' else 'unused, nonexistent', result.stderr)
                # The Actions fallback also cannot claim an earlier run's keys.
                subprocess.run(['bash', str(ROOT / 'ci/cleanup-signing-material.sh'),
                                '--owner', 'current-run', str(output)], check=True)
                for path, data in sentinels.items():
                    self.assertEqual(path.read_bytes(), data)

    def test_fallback_preserves_unclaimed_or_symlinked_marker_keys(self):
        for marker_kind in ('missing', 'symlink'):
            with self.subTest(marker_kind=marker_kind), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp)
                key = output / 'workspace/keys/swu-signing.key'
                key.parent.mkdir(parents=True)
                key.write_bytes(b'unclaimed key must survive\n')
                if marker_kind == 'symlink':
                    other = output / 'other-marker'
                    other.write_text('current-run\n')
                    (output / '.pib-smoke-owner').symlink_to(other)
                subprocess.run(['bash', str(ROOT / 'ci/cleanup-signing-material.sh'),
                                '--owner', 'current-run', str(output)], check=True)
                self.assertEqual(key.read_bytes(), b'unclaimed key must survive\n')


if __name__ == '__main__':
    unittest.main()
