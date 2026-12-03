"""Gate SDK latest on SWU qualification without delaying container publication."""
import importlib.util
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('builder_image', ROOT / 'palette-image-builder/ci/builder_image.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def workflow(name):
    return yaml.safe_load((ROOT / '.github/workflows' / name).read_text())


def ancestors(jobs, name):
    result = set()
    pending = [name]
    while pending:
        needs = jobs[pending.pop()].get('needs', [])
        for dependency in ([needs] if isinstance(needs, str) else needs):
            if dependency not in result:
                result.add(dependency)
                pending.append(dependency)
    return result


class WorkflowDependencies(unittest.TestCase):
    def test_sdk_latest_waits_for_sample_images_after_container_publication(self):
        jobs = workflow('docker-build.yml')['jobs']
        gate = ancestors(jobs, 'mark-vulcan-install-stub-latest')
        self.assertIn('palette-image-builder', gate)
        self.assertIn('sample-images', gate)
        self.assertIn('sample-images', jobs['mark-vulcan-install-stub-latest']['needs'])
        # Keep the normal success condition: failures and cancellations must block latest.
        self.assertEqual(jobs['mark-vulcan-install-stub-latest']['if'],
                         "github.event_name != 'pull_request'")
        self.assertNotIn('sample-images', ancestors(jobs, 'promote'))
        self.assertNotIn('sample-images', ancestors(jobs, 'publish-vulcan-install-stub'))
        sample = jobs['sample-images']
        self.assertEqual(sample['needs'], 'palette-image-builder')
        self.assertEqual(sample['with']['image_resource'], '${{ needs.palette-image-builder.outputs.image_resource }}')
        pib = workflow('palette-image-builder.yml')['jobs']
        self.assertNotIn('publish-swu-package', pib)
        # Forks qualify only Neat minimal on ARM without a published digest.
        for step in pib['build']['steps']:
            if 'tests/smoke.sh' in step.get('run', ''):
                self.assertEqual(step['if'], "github.event_name == 'pull_request' && matrix.arch == 'aarch64'")
                self.assertEqual(step['env']['PIB_EXAMPLE'], 'neat-minimal')

    def test_only_neat_minimal_on_arm_gates_swu_publication(self):
        jobs = workflow('pib-swu.yml')['jobs']
        qualify = jobs['qualify']
        self.assertNotIn('strategy', qualify)
        self.assertEqual(qualify['runs-on'], [
            'self-hosted', 'linux', 'arm64',
            "vulcan-${{ vars.VULCAN_ENV || 'production' }}", 'ubuntu', 'default',
        ])
        self.assertEqual(qualify['environment'], "${{ vars.VULCAN_ENV || 'production' }}")
        self.assertEqual(qualify['env']['PIB_EXAMPLE'], 'neat-minimal')
        self.assertNotIn('publish-swu-package', jobs)
        self.assertEqual(qualify['permissions']['id-token'], 'write')
        publish = next(s for s in qualify['steps'] if s.get('name') == 'Publish Neat image package directly to Vulcan')
        self.assertTrue(publish['uses'].startswith('sima-neat/.github/actions/vulcan-publish-artifacts@'))
        self.assertEqual(publish['with']['local_path'], '${{ runner.temp }}/pib-swu-package')
        self.assertEqual(publish['with']['artifact_folder'], 'neat-minimal')
        self.assertEqual(publish['with']['min_artifact_count'], 12)
        self.assertLess(next(i for i,s in enumerate(qualify['steps'])
                            if s.get('name') == 'Discard generated signing identities'),
                        qualify['steps'].index(publish))
        uploads = [s for s in qualify['steps'] if s.get('uses', '').startswith('actions/upload-artifact@')]
        self.assertEqual(len(uploads), 1)
        self.assertIn('pib-swu-qualification', uploads[0]['with']['name'])
        self.assertNotIn('pib-swu-package', uploads[0]['with']['path'])
        pull = next(s for s in jobs['qualify']['steps'] if s.get('name') == 'Pull the exact published PIB container')
        self.assertIn('docker pull "$image"', pull['run'])
        self.assertIn('org.opencontainers.image.revision', pull['run'])
        self.assertIn('"$GITHUB_SHA"', pull['run'])
        self.assertEqual(pull['env']['IMAGE_RESOURCE'], '${{ inputs.image_resource }}')

    def test_only_immutable_owned_builder_images_are_accepted(self):
        digest = 'a' * 64
        for repo in ('palette-image-builder', 'palette-image-builder-develop', 'palette-image-builder-codex-branch'):
            resource = f'ghcr:sima-neat/{repo}@sha256:{digest}'
            self.assertEqual(builder.docker_reference(resource, 'SiMa-Neat'), resource.replace('ghcr:', 'ghcr.io/', 1))
        for resource in ('ghcr:sima-neat/palette-image-builder:latest',
                         f'ghcr:other/palette-image-builder@sha256:{digest}',
                         f'ghcr:sima-neat/sdk@sha256:{digest}',
                         'ghcr:sima-neat/palette-image-builder@sha256:abc'):
            with self.subTest(resource=resource), self.assertRaises(ValueError):
                builder.docker_reference(resource, 'sima-neat')


if __name__ == '__main__':
    unittest.main()
