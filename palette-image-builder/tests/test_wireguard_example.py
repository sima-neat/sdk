"""Neat Minimal pins its WireGuard kernel change and remains a minimal image."""
import importlib.util
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples/neat-minimal'


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), EXAMPLE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kernel = load('prepare-kernel')
builder = load('configure-builder')


class WireGuardExample(unittest.TestCase):
    def git(self, path, *args):
        return subprocess.check_output(['git', '-C', str(path), *args], text=True).strip()

    def test_builder_uses_the_example_release_for_images_and_packages(self):
        for with_sbp in (False, True):
            with self.subTest(with_sbp=with_sbp), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'versions.json').write_text('{"platform": "3.0.1"}')
                release = root / 'pib-release'
                release.write_text('3.0.0\n')
                sources = root / 'sources.json'
                if with_sbp:
                    sources.write_text('{"release": "3.0.0", "kernel": "preserve"}')
                builder.configure(root, release, sources)
                self.assertEqual(release.read_text(), '3.0.1\n')
                if with_sbp:
                    self.assertEqual(json.loads(sources.read_text()),
                                     {'release': '3.0.1', 'kernel': 'preserve'})
                else:
                    self.assertFalse(sources.exists())

    def test_pinned_source_is_shallow_reproducible_and_clones_without_the_upstream(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / 'source'
            source.mkdir()
            subprocess.run(['git', 'init', '-q', str(source)], check=True)
            (source / 'untouched').write_text('keep this\n')
            subprocess.run(['git', '-C', str(source), 'add', '.'], check=True)
            identity = ['-c', 'user.name=fixture', '-c', 'user.email=fixture@localhost',
                        '-c', 'commit.gpgsign=false']
            subprocess.run(['git', '-C', str(source), *identity, 'commit', '-qm', 'ancestor'], check=True)
            ancestor = self.git(source, 'rev-parse', 'HEAD')
            config = source / 'defconfig'
            config.write_text('CONFIG_NET=y\nCONFIG_INET=y\n# CONFIG_WIREGUARD is not set\n')
            subprocess.run(['git', '-C', str(source), 'add', '.'], check=True)
            subprocess.run(['git', '-C', str(source), *identity, 'commit', '-qm', 'base'], check=True)
            base = self.git(source, 'rev-parse', 'HEAD')
            # The pin is neither the root commit nor the moving default branch's tip.
            (source / 'unrelated').write_text('do not fetch\n')
            subprocess.run(['git', '-C', str(source), 'add', '.'], check=True)
            subprocess.run(['git', '-C', str(source), *identity, 'commit', '-qm', 'later'], check=True)
            tip = self.git(source, 'rev-parse', 'HEAD')
            subprocess.run(['git', '-C', str(source), 'tag', 'unrelated-release'], check=True)
            recipe = root / 'recipe.json'
            recipe.write_text(json.dumps({'repository': str(source), 'commit': base, 'config': 'defconfig',
                                          'symbol': 'CONFIG_WIREGUARD', 'value': 'm', 'branch': 'pib-wireguard'}))
            a = kernel.prepare(root / 'a.git', str(source), recipe)
            b = kernel.prepare(root / 'b.git', str(source), recipe)
            self.assertEqual(a['custom_commit'], b['custom_commit'])
            self.assertEqual(self.git(root / 'a.git', 'rev-parse', '--is-bare-repository'), 'true')
            self.assertFalse((root / 'a.git/objects/info/alternates').exists())
            self.assertEqual(self.git(root / 'a.git', 'rev-parse', '--is-shallow-repository'), 'true')
            self.assertEqual(self.git(root / 'a.git', 'rev-list', '--count', 'HEAD'), '2')
            self.assertEqual(self.git(root / 'a.git', 'rev-parse', 'HEAD^'), base)
            self.assertEqual(self.git(root / 'a.git', 'tag'), '')
            for missing in (ancestor, tip):
                self.assertNotEqual(subprocess.run(['git', '-C', str(root / 'a.git'),
                                                   'cat-file', '-e', missing],
                                                  capture_output=True).returncode, 0)
            self.assertEqual(self.git(root / 'a.git', 'diff-tree', '--no-commit-id', '--name-only', '-r', 'HEAD'), 'defconfig')
            self.assertEqual(self.git(root / 'a.git', 'show', 'HEAD:defconfig'), 'CONFIG_NET=y\nCONFIG_INET=y\nCONFIG_WIREGUARD=m')
            self.assertIn('# CONFIG_WIREGUARD is not set', config.read_text())
            with self.assertRaisesRegex(ValueError, 'exists'):
                kernel.prepare(root / 'a.git', str(source), recipe)
            launcher = runpy.run_path(str(ROOT / 'host/pib'))
            self.assertEqual(launcher['kernel_repository']({'PIB_KERNEL_SRC': str(root / 'a.git')}, root),
                             (root / 'a.git', root / 'a.git'))
            shutil.rmtree(source)
            # Exercise a transport clone, as sbp does after the read-only source is mounted.
            checkout = root / 'build'
            subprocess.run(['git', 'clone', '--branch', 'pib-wireguard',
                            (root / 'a.git').as_uri(), str(checkout)], check=True)
            subprocess.run(['git', '-C', str(checkout), 'fsck', '--full'], check=True)
            self.assertEqual(self.git(checkout, 'rev-parse', 'HEAD'), a['custom_commit'])
            self.assertEqual((checkout / 'untouched').read_text(), 'keep this\n')
            self.assertIn('CONFIG_WIREGUARD=m', (checkout / 'defconfig').read_text())


    def test_runtime_preparation_requires_the_custom_kernel_before_downloading(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            result = subprocess.run(['python3', str(EXAMPLE / 'prepare.py')], cwd=ws,
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Build the pinned kernel first', result.stderr)
            self.assertFalse((ws / 'downloads').exists())

    def test_image_hook_refuses_a_kernel_without_the_wireguard_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'boot').mkdir()
            (root / 'boot/config-6.18.3-modalix').write_text('# CONFIG_WIREGUARD is not set\n')
            result = subprocess.run(['sh', str(EXAMPLE / 'hooks/enable-example.sh'), str(root)],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('CONFIG_WIREGUARD=m', result.stderr)


if __name__ == '__main__':
    unittest.main()
