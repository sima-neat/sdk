"""Exercise real S3 operations against Moto, including permanent version retention."""
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import boto3
from moto import mock_aws
import pytest

spec = importlib.util.spec_from_file_location('daily_images', Path(__file__).parents[2] / 'scripts/sync-daily-platform-images.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def artifactory():
    with patch.object(m.netrc, 'netrc') as credentials:
        credentials.return_value.authenticators.return_value = ('test-user', '', 'test-password')
        return m.Artifactory()


class Ready:
    def observe(self, build, files):
        return True

    def reset(self, build):
        pass


def mirror(*args, **kwargs):
    # Existing transfer/retention cases start with an already stable inventory.
    kwargs.setdefault('readiness', Ready())
    return m.mirror(*args, **kwargs)


def name(number):
    return f'3.0.0_daily_develop_B{number}'


class Source:
    def __init__(self, numbers):
        self.names = {name(n) for n in numbers}
        self.downloads = []
        self.fail = False

    def builds(self):
        return self.names

    def files(self, build):
        return [{'path': 'image.wic.gz', 'size': 5, 'sha256': hashlib.sha256(b'image').hexdigest()}]

    def download(self, build, artifact, target):
        self.downloads.append(build)
        if self.fail:
            raise ValueError('Interrupted download')
        Path(target).write_bytes(b'image')


@pytest.fixture(autouse=True)
def no_production_retirements(monkeypatch):
    # Most fixtures exercise synthetic release histories, including B2479.
    monkeypatch.setattr(m, 'RETIRED_BUILDS', set())


@pytest.fixture
def s3():
    with mock_aws():
        client = boto3.client('s3', region_name='us-east-1')
        client.create_bucket(Bucket=m.BUCKET)
        client.put_bucket_versioning(Bucket=m.BUCKET, VersioningConfiguration={'Status': 'Enabled'})
        yield client


def test_latest_twenty_one_numeric_order_and_noop(s3):
    source = Source(range(990, 1015))
    result = mirror(source, s3, True)
    assert [b['name'] for b in result['builds']] == [name(n) for n in range(1014, 993, -1)]
    assert len(source.downloads) == 21
    version = s3.head_object(Bucket=m.BUCKET, Key=m.PREFIX + 'index.json')['VersionId']
    mirror(source, s3, True)
    assert len(source.downloads) == 21
    assert s3.head_object(Bucket=m.BUCKET, Key=m.PREFIX + 'index.json')['VersionId'] == version


def test_retention_deletes_versions_markers_and_partial_builds_only(s3):
    mirror(Source(range(1, 22)), s3, True)
    old_key = m.PREFIX + name(1) + '/image.wic.gz'
    s3.put_object(Bucket=m.BUCKET, Key=old_key, Body=b'obsolete')
    s3.delete_object(Bucket=m.BUCKET, Key=old_key)
    partial = m.PREFIX + name(0) + '/partial.wic'
    s3.put_object(Bucket=m.BUCKET, Key=partial, Body=b'partial')
    protected = [
        m.PREFIX + '2.0.0_daily_develop_B1/image.wic',
        m.PREFIX + '4.0.0_daily_develop_B1/image.wic',
        m.PREFIX + '3.1.0_release_feature_B1/image.wic',
        m.PREFIX + '3.1.0_daily_develop_B1',
        'sdk/keep', m.PREFIX + 'notes.txt',
    ]
    for key in protected:
        s3.put_object(Bucket=m.BUCKET, Key=key, Body=b'keep')
    result = mirror(Source(range(2, 23)), s3, True)
    assert len(result['builds']) == 21
    versions = s3.list_object_versions(Bucket=m.BUCKET)
    keys = {o['Key'] for o in versions.get('Versions', []) + versions.get('DeleteMarkers', [])}
    assert old_key not in keys and partial not in keys
    assert set(protected) <= keys


def test_failed_upload_preserves_index_and_old_builds(s3):
    mirror(Source(range(1, 22)), s3, True)
    before = m.read_json(s3, m.PREFIX + 'index.json')
    source = Source(range(2, 23))
    source.fail = True
    with pytest.raises(ValueError, match='Interrupted'):
        mirror(source, s3, True)
    assert m.read_json(s3, m.PREFIX + 'index.json') == before
    assert name(1) in m.existing_builds(s3)


def test_preview_and_empty_source_never_write(s3):
    assert len(mirror(Source([1]), s3)['builds']) == 1
    assert s3.list_objects_v2(Bucket=m.BUCKET)['KeyCount'] == 0
    with pytest.raises(ValueError, match=r'No supported 3\.x\.y'):
        mirror(Source([]), s3, True)


def test_upstream_removal_keeps_recent_successful_builds(s3):
    mirror(Source([1, 2]), s3, True)
    assert len(mirror(Source([3]), s3, True)['builds']) == 3


def test_changed_published_build_is_not_overwritten(s3):
    source = Source([1])
    mirror(source, s3, True)
    source.files = lambda build: [{'path': 'image.wic.gz', 'size': 7, 'sha256': '0' * 64}]
    with pytest.raises(ValueError, match='changed upstream'):
        mirror(source, s3, True)


@pytest.mark.parametrize('path', ['../evil', '/tmp/evil', 'x/../evil', 'x//evil', 'x\\evil'])
def test_unsafe_source_paths(path):
    with pytest.raises(ValueError):
        m.safe_path(path)


def test_checksum_mismatch(tmp_path):
    source = artifactory()
    source.open = lambda path: io.BytesIO(b'bad image')
    with pytest.raises(ValueError, match='Checksum/size mismatch'):
        source.download(name(1), Source([1]).files(name(1))[0], tmp_path / 'image')


def test_listing_filters_other_release_lines():
    source = artifactory()
    source.info = lambda path: {'children': [
        {'uri': '/' + name(1168), 'folder': True},
        {'uri': '/3.0.1_daily_develop_B1169', 'folder': True},
        {'uri': '/3.1.0_daily_develop_B1169', 'folder': True},
        {'uri': '/4.0.0_daily_develop_B1169', 'folder': True},
        {'uri': '/3.1.bad_daily_develop_B1169', 'folder': True},
        {'uri': '/3.0.0_release_B1170', 'folder': True},
        {'uri': '/' + name(1171), 'folder': False},
    ]}
    assert source.builds() == {name(1168), '3.0.1_daily_develop_B1169', '3.1.0_daily_develop_B1169'}


def test_missing_image_fails_closed():
    source = artifactory()
    source.info = lambda path: {'children': []}
    with pytest.raises(ValueError, match='No platform image'):
        source.files(name(1))


def test_retention_reports_partial_delete_errors():
    s3 = Mock()
    s3.get_paginator.return_value.paginate.return_value = [{'Versions': [
        {'Key': m.PREFIX + name(1) + '/image.wic', 'VersionId': 'old'}]}]
    s3.delete_objects.return_value = {'Errors': [{'Code': 'AccessDenied'}]}
    with pytest.raises(RuntimeError, match='Retention failed'):
        m.prune(s3, set())


def test_failed_index_publication_never_prunes(s3, monkeypatch):
    mirror(Source(range(1, 22)), s3, True)
    original = m.put_json
    def put(client, key, data):
        if key.endswith('/index.json'):
            raise RuntimeError('Index write failed')
        original(client, key, data)
    monkeypatch.setattr(m, 'put_json', put)
    with pytest.raises(RuntimeError, match='Index write failed'):
        mirror(Source(range(2, 23)), s3, True)
    assert name(1) in m.existing_builds(s3)
    assert len(m.read_json(s3, m.PREFIX + 'index.json')['builds']) == 21


def test_workflow_runs_image_phase_on_same_runner_and_publish_gate():
    import yaml
    workflow = yaml.safe_load((Path(__file__).parents[2] / '.github/workflows/sync-debian-pre-release-mirror.yml').read_text())
    assert list(workflow['jobs']) == ['sync']
    job = workflow['jobs']['sync']
    assert job['runs-on'] == ['self-hosted', 'Linux', 'X64', 'apt-mirror']
    step = next(s for s in job['steps'] if 'sync-daily-platform-images.py' in s.get('run', ''))
    assert 'daily_credentials.outcome' in step['if']
    assert 'github.event_name' in step['run'] and 'inputs.publish' in step['run']
    assert 'ARTIFACTORY_READ_TOKEN' not in str(step)


def test_retention_spans_version_pages_and_delete_batches():
    s3 = Mock()
    versions = [{'Key': m.PREFIX + name(1) + f'/{n}.wic', 'VersionId': str(n)} for n in range(1001)]
    s3.get_paginator.return_value.paginate.return_value = [
        {'Versions': versions[:1000]}, {'Versions': versions[1000:]}]
    s3.delete_objects.return_value = {}
    assert m.prune(s3, {name(2)}) == 1001
    assert [len(call.kwargs['Delete']['Objects']) for call in s3.delete_objects.call_args_list] == [1000, 1]


def test_image_report_survives_retention_failure(s3, tmp_path, monkeypatch):
    report = tmp_path / 'result.json'
    monkeypatch.setattr(m, 'prune', Mock(side_effect=RuntimeError('Retention failed')))
    with pytest.raises(RuntimeError, match='Retention failed'):
        mirror(Source([1]), s3, True, report_path=report)
    assert json.loads(report.read_text())['versions'] == [name(1)]
    assert m.read_json(s3, m.PREFIX + 'index.json') is not None


def test_failed_download_and_preview_do_not_report_published_images(s3, tmp_path):
    report = tmp_path / 'result.json'
    source = Source([1])
    mirror(source, s3, report_path=report)
    assert not report.exists()
    source.fail = True
    with pytest.raises(ValueError, match='Interrupted'):
        mirror(source, s3, True, report_path=report)
    assert not report.exists()


def test_partial_inventory_must_stabilize_across_runs(s3, tmp_path):
    now = [0]
    readiness = m.BuildReadiness(tmp_path, clock=lambda: now[0])
    source = Source([1])
    assert mirror(source, s3, True, readiness=readiness) is None
    assert source.downloads == []
    # The image appeared first; a supporting file arrives before the next run.
    files = source.files(name(1))
    files.append(dict(files[0], path='support.txt'))
    source.files = lambda build: files
    now[0] = 1800
    assert mirror(source, s3, True, readiness=readiness) is None
    assert m.read_json(s3, m.PREFIX + 'index.json') is None
    # A fresh process loads the persisted observation and still waits 30 min.
    readiness = m.BuildReadiness(tmp_path, clock=lambda: now[0])
    now[0] = 3599
    assert mirror(source, s3, True, readiness=readiness) is None
    now[0] = 3600
    result = mirror(source, s3, True, readiness=readiness)
    assert len(result['builds'][0]['files']) == 2


def test_pending_new_build_does_not_evict_completed_builds(s3, tmp_path):
    mirror(Source(range(1, 22)), s3, True)
    result = mirror(Source(range(1, 23)), s3, True, readiness=m.BuildReadiness(tmp_path))
    assert [b['name'] for b in result['builds']] == [name(n) for n in range(21, 0, -1)]
    assert name(1) in m.existing_builds(s3)
    assert name(22) not in m.existing_builds(s3)


def test_listing_changed_during_transfer_does_not_publish_manifest_or_index(s3, tmp_path):
    mirror(Source([1]), s3, True)
    previous = m.read_json(s3, m.PREFIX + 'index.json')
    source = Source([2])
    original_files = source.files
    def download(build, artifact, target):
        Path(target).write_bytes(b'image')
        source.files = lambda build: original_files(build) + [dict(original_files(build)[0], path='late.txt')]
    source.download = download
    with pytest.raises(ValueError, match='Build changed during transfer'):
        mirror(source, s3, True, readiness=Ready())
    assert m.read_json(s3, m.PREFIX + name(2) + '/manifest.json') is None
    assert m.read_json(s3, m.PREFIX + 'index.json') == previous
    assert name(1) in m.existing_builds(s3)


def test_no_image_resets_stability_and_does_not_block_other_builds(s3, tmp_path):
    readiness = m.BuildReadiness(tmp_path, clock=lambda: 0)
    source = Source([1, 2])
    files = source.files(name(2))
    readiness.observe(name(2), files)
    def listing(build):
        if build == name(2):
            raise m.IncompleteBuild('Image still uploading')
        return files
    source.files = listing
    assert mirror(source, s3, True, readiness=readiness) is None
    assert not (readiness.root / f'{name(2)}.json').exists()
    assert (readiness.root / f'{name(1)}.json').exists()


def test_all_pending_run_without_stored_manifests_skips_sysroot_check(s3, tmp_path):
    report = tmp_path / 'result.json'
    report.write_text('{"result":"Published","versions":["old"]}')
    source = Source([1, 2])
    readiness = m.BuildReadiness(tmp_path / 'readiness', clock=lambda: 0)
    assert mirror(source, s3, True, report_path=report, readiness=readiness) is None
    assert not report.exists() and source.downloads == []
    assert m.read_json(s3, m.PREFIX + 'index.json') is None
    readiness_report = tmp_path / 'sysroot-readiness.json'
    readiness_report.write_text('{"builds": []}')
    checker = Path(__file__).parents[2] / 'scripts/check-firmware-sysroots.py'
    result = subprocess.run([sys.executable, str(checker), '--image-report', str(report),
                             '--report', str(readiness_report)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'no published image results to check' in result.stdout
    assert not readiness_report.exists()


def test_checksum_change_restarts_stability_timer(tmp_path):
    now = [0]
    readiness = m.BuildReadiness(tmp_path, clock=lambda: now[0])
    files = Source([1]).files(name(1))
    assert not readiness.observe(name(1), files)
    now[0] = 1800
    changed = [dict(files[0], sha256='0' * 64)]
    assert not readiness.observe(name(1), changed)
    now[0] = 3600
    assert readiness.observe(name(1), changed)


def test_artifactory_uses_netrc_for_metadata_and_downloads(tmp_path):
    credentials = tmp_path / '.netrc'
    credentials.write_text('machine artifacts.eng.sima.ai login reader password secret\n')
    credentials.chmod(0o600)
    source = m.Artifactory(str(credentials))
    requests = []
    def open_request(request, **kwargs):
        requests.append(request)
        if '/api/storage/' in request.full_url:
            return io.BytesIO(b'{"children": []}')
        return io.BytesIO(b'image')
    source.opener.open = open_request
    assert source.info(m.ROOT) == {'children': []}
    source.download(name(1), Source([1]).files(name(1))[0], tmp_path / 'image')
    for request in requests:
        assert request.get_header('Authorization') == 'Basic ' + m.base64.b64encode(b'reader:secret').decode()
        assert request.full_url.startswith(m.SOURCE + '/')


def test_artifactory_reads_default_runner_netrc():
    with patch.object(m.netrc, 'netrc') as credentials:
        credentials.return_value.authenticators.return_value = ('reader', '', 'password')
        m.Artifactory()
        credentials.assert_called_once_with(None)
        credentials.return_value.authenticators.assert_called_once_with('artifacts.eng.sima.ai')


def test_netrc_errors_do_not_leak_credentials(tmp_path):
    credentials = tmp_path / '.netrc'
    credentials.write_text('machine artifacts.eng.sima.ai login reader password secret invalid-secret-field')
    with pytest.raises(ValueError, match='Cannot read runner .netrc') as error:
        m.Artifactory(str(credentials))
    assert 'secret' not in str(error.value)
    with pytest.raises(ValueError, match='Cannot read runner .netrc'):
        m.Artifactory(str(tmp_path / 'missing'))
    credentials.write_text('machine unrelated.example login reader password secret\n')
    with pytest.raises(ValueError, match='requires login and password'):
        m.Artifactory(str(credentials))


def test_netrc_credentials_are_not_forwarded_on_redirect():
    source = artifactory()
    with pytest.raises(ValueError, match='redirects are not allowed'):
        m.NoRedirect().redirect_request(None, None, 302, 'Found', {}, 'https://other.example/image')


def test_old_build_publishes_on_first_observation(s3, tmp_path):
    source = Source([1])
    original = source.files(name(1))
    source.files = lambda build: [dict(f, source_updated_at=0) for f in original]
    result = mirror(source, s3, True, readiness=m.BuildReadiness(tmp_path, clock=lambda: 1800))
    assert result['builds'][0]['name'] == name(1)
    assert len(source.downloads) == 1
    assert 'source_updated_at' not in result['builds'][0]['files'][0]
    # Adding readiness metadata does not invalidate an existing manifest.
    mirror(source, s3, True, readiness=m.BuildReadiness(tmp_path, clock=lambda: 1801))
    assert len(source.downloads) == 1


def test_newest_supporting_file_controls_age(s3, tmp_path):
    now = [1800]
    readiness = m.BuildReadiness(tmp_path, clock=lambda: now[0])
    source = Source([1])
    image = dict(source.files(name(1))[0], source_updated_at=0)
    support = dict(image, path='support.txt', source_updated_at=1700)
    source.files = lambda build: [image, support]
    assert mirror(source, s3, True, readiness=readiness) is None
    assert source.downloads == []
    now[0] = 3499
    assert mirror(source, s3, True, readiness=readiness) is None
    now[0] = 3500
    assert len(mirror(source, s3, True, readiness=readiness)['builds'][0]['files']) == 2


def test_future_file_time_cannot_be_bypassed_by_local_observations(tmp_path):
    now = [0]
    readiness = m.BuildReadiness(tmp_path, clock=lambda: now[0])
    files = [dict(Source([1]).files(name(1))[0], source_updated_at=7200)]
    assert not readiness.observe(name(1), files)
    now[0] = 3600
    assert not readiness.observe(name(1), files)
    now[0] = 9000
    assert readiness.observe(name(1), files)


def test_latest_file_timestamp_includes_creation_modification_and_update():
    assert m.latest_file_timestamp({
        'created': '2026-09-10T01:00:00Z',
        'lastModified': '2026-09-09T23:00:00Z',
    }) == m.datetime(2026, 9, 10, 1, tzinfo=m.timezone.utc).timestamp()
    assert m.latest_file_timestamp({
        'created': '2026-09-09T23:00:00Z',
        'lastModified': '2026-09-10T02:00:00+01:00',
        'lastUpdated': '2026-09-10T02:00:00Z',
    }) == m.datetime(2026, 9, 10, 2, tzinfo=m.timezone.utc).timestamp()


@pytest.mark.parametrize('metadata', [
    {}, {'created': '2026-09-10T01:00:00Z'},
    {'created': 'bad', 'lastModified': '2026-09-10T01:00:00Z'},
    {'created': '2026-09-10T01:00:00', 'lastModified': '2026-09-10T01:00:00Z'},
    {'created': '2026-09-10T01:00:00Z', 'lastModified': '2026-09-10T01:00:00Z', 'lastUpdated': 'bad'},
])
def test_missing_or_invalid_timestamps_require_stable_observations(metadata, tmp_path):
    timestamp = m.latest_file_timestamp(metadata)
    assert timestamp is None
    now = [0]
    readiness = m.BuildReadiness(tmp_path, clock=lambda: now[0])
    files = [dict(Source([1]).files(name(1))[0], source_updated_at=timestamp)]
    assert not readiness.observe(name(1), files)
    now[0] = 1800
    assert readiness.observe(name(1), files)


def test_artifactory_keeps_file_timestamps_from_recursive_inventory():
    source = artifactory()
    source.info = Mock(side_effect=[
        {'children': [{'uri': '/images', 'folder': True}]},
        {'children': [{'uri': '/image.wic', 'folder': False}]},
        {'size': 5, 'checksums': {'sha256': 'a' * 64},
         'created': '2026-09-10T01:00:00Z', 'lastModified': '2026-09-10T02:00:00Z'},
    ])
    files = source.files(name(1))
    assert files[0]['path'] == 'images/image.wic'
    assert files[0]['source_updated_at'] == m.datetime(2026, 9, 10, 2, tzinfo=m.timezone.utc).timestamp()


def test_unknown_timestamp_cannot_bypass_another_files_future_timestamp(tmp_path):
    now = [0]
    readiness = m.BuildReadiness(tmp_path, clock=lambda: now[0])
    files = Source([1]).files(name(1))
    files.append(dict(files[0], path='support.txt', source_updated_at=7200))
    assert not readiness.observe(name(1), files)
    now[0] = 3600
    assert not readiness.observe(name(1), files)


def test_reducing_retention_reuses_latest_twenty_one_and_removes_old_versions(s3, monkeypatch):
    source = Source(range(1, 26))
    with monkeypatch.context() as previous_policy:
        previous_policy.setattr(m, 'KEEP', 25)
        mirror(source, s3, True)
    source.downloads.clear()
    result = mirror(source, s3, True)
    assert result['retention_count'] == 21
    assert [build['name'] for build in result['builds']] == [name(n) for n in range(25, 4, -1)]
    assert source.downloads == []
    versions = s3.list_object_versions(Bucket=m.BUCKET, Prefix=m.PREFIX)
    for obj in versions.get('Versions', []) + versions.get('DeleteMarkers', []):
        build = obj['Key'][len(m.PREFIX):].split('/')[0]
        if m.BUILD.fullmatch(build):
            assert m.rank(build)[0] >= 5


def test_report_only_lists_builds_with_copied_artifacts(s3, tmp_path):
    report = tmp_path / 'result.json'
    mirror(Source(range(1, 22)), s3, True)
    mirror(Source(range(2, 23)), s3, True, report_path=report)
    data = json.loads(report.read_text())
    assert len(data['versions']) == 21
    assert data['copied_versions'] == [name(22)]
    mirror(Source(range(2, 23)), s3, True, report_path=report)
    assert json.loads(report.read_text())['copied_versions'] == []


def test_failed_run_removes_stale_report(s3, tmp_path):
    report = tmp_path / 'result.json'
    report.write_text('{"result":"Published","copied_versions":["old"]}')
    source = Source([1])
    source.fail = True
    with pytest.raises(ValueError, match='Interrupted'):
        mirror(source, s3, True, report_path=report)
    assert not report.exists()


@pytest.mark.parametrize("failed_index", ["index.json", "index-v2.json"])
def test_index_publication_retry_reports_new_build_without_reupload(s3, tmp_path, monkeypatch, failed_index):
    report = tmp_path / 'result.json'
    mirror(Source([1]), s3, True)
    source = Source([1, 2])
    original_put = m.put_json
    def fail_index(client, key, value):
        if key == m.PREFIX + failed_index:
            raise RuntimeError('Index publication failed')
        return original_put(client, key, value)
    monkeypatch.setattr(m, 'put_json', fail_index)
    with pytest.raises(RuntimeError, match='Index publication failed'):
        mirror(source, s3, True, report_path=report)
    assert source.downloads == [name(2)]
    assert not report.exists()
    monkeypatch.setattr(m, 'put_json', original_put)
    mirror(source, s3, True, report_path=report)
    assert source.downloads == [name(2)]
    assert json.loads(report.read_text())['copied_versions'] == [name(2)]
    mirror(source, s3, True, report_path=report)
    assert json.loads(report.read_text())['copied_versions'] == []


def test_master_and_develop_share_retention_and_pruning(s3):
    master_channel = "pre-release"
    master = lambda n: f'3.1.0_{master_channel}_master_B{n}'
    source = Source(range(1, 21))
    source.names.add(master(21))
    mirror(source, s3, True)
    old = m.PREFIX + name(1) + '/image.wic.gz'
    source.names.add(master(22))
    result = mirror(source, s3, True)
    assert len(result['builds']) == 21
    assert [b['name'] for b in result['builds'][:2]] == [master(22), master(21)]
    assert old not in {o['Key'] for o in s3.list_object_versions(Bucket=m.BUCKET).get('Versions', [])}
    # All 21 slots can later be occupied by develop, including pruning master.
    mirror(Source(range(30, 51)), s3, True)
    assert m.existing_builds(s3) == {name(n) for n in range(30, 51)}


def test_master_discovery_excludes_unrelated_prerelease_branches():
    source = artifactory()
    names = ['3.0.0_pre-release_master_B2254', '3.0.0_pre-release_feature_B2255',
             '3.1.0_pre-release_master_B2256']
    source.info = lambda path: {'children': [{'uri': '/' + n, 'folder': True} for n in names]}
    assert source.builds() == {names[0], names[2]}


def test_release_master_discovery_and_retention(s3):
    release = '3.0.0_release_master_B2479'
    source = artifactory()
    names = [release, '3.0.0_release_feature_B2480', '3.1.0_release_master_B2481']
    source.info = lambda path: {'children': [{'uri': '/' + n, 'folder': True} for n in names]}
    assert source.builds() == {release, names[2]}
    assert m.rank(release)[0] == 2479


def test_release_catalog_preserves_legacy_readers_and_announcements(s3, tmp_path):
    release = '3.0.1_release_master_B2479'
    daily = '3.1.0_daily_develop_B2480'
    source = Source([2478])
    source.names.update({release, daily})
    report = tmp_path / 'report.json'
    mirror(source, s3, True, report_path=report)
    legacy = m.read_json(s3, m.PREFIX + 'index.json')
    complete = m.read_json(s3, m.PREFIX + 'index-v2.json')
    assert legacy['version_prefix'] == '3.0.0_'
    assert [b['name'] for b in legacy['builds']] == [name(2478)]
    assert complete['version_prefix'] == '3.'
    assert complete['pinned_builds'] == [release]
    assert [b['name'] for b in complete['builds']] == [daily, release, name(2478)]
    assert json.loads(report.read_text())['copied_versions'] == [daily, release, name(2478)]
    mirror(source, s3, True, report_path=report)
    assert json.loads(report.read_text())['copied_versions'] == []


@pytest.mark.parametrize('failed_index', ['index.json', 'index-v2.json'])
def test_release_catalog_retry_announces_new_builds_once(s3, tmp_path, monkeypatch, failed_index):
    mirror(Source([1]), s3, True)
    source = Source([1, 2])
    release = '3.0.1_release_master_B2479'
    daily = '3.1.0_daily_develop_B2480'
    source.names.update({release, daily})
    report = tmp_path / 'report.json'
    original = m.put_json
    def fail(client, key, value):
        if key == m.PREFIX + failed_index:
            raise RuntimeError('Index publication failed')
        return original(client, key, value)
    monkeypatch.setattr(m, 'put_json', fail)
    with pytest.raises(RuntimeError, match='Index publication failed'):
        mirror(source, s3, True, report_path=report)
    assert not report.exists()
    monkeypatch.setattr(m, 'put_json', original)
    mirror(source, s3, True, report_path=report)
    assert json.loads(report.read_text())['copied_versions'] == [daily, release, name(2)]
    assert source.downloads == [daily, release, name(2)]
    mirror(source, s3, True, report_path=report)
    assert json.loads(report.read_text())['copied_versions'] == []


def test_release_master_survives_newer_rolling_builds_and_upstream_removal(s3):
    release = '3.0.0_release_master_B2479'
    initial = Source(range(2458, 2479))
    initial.names.add(release)
    result = mirror(initial, s3, True)
    assert len(result['builds']) == 22
    assert result['pinned_builds'] == [release]
    # More than 21 newer builds cannot evict the release, even after Artifactory removes it.
    newer = Source(range(2500, 2530))
    result = mirror(newer, s3, True)
    expected = {name(n) for n in range(2509, 2530)} | {release}
    assert {b['name'] for b in result['builds']} == expected
    assert m.existing_builds(s3) == expected
    assert m.read_json(s3, m.PREFIX + release + '/manifest.json')['name'] == release
    assert len(m.read_json(s3, m.PREFIX + 'index.json')['builds']) == 21
    assert release in {b['name'] for b in m.read_json(s3, m.PREFIX + 'index-v2.json')['builds']}


def test_prune_never_deletes_release_versions_markers_or_partial_uploads(s3):
    prefix = m.PREFIX + '3.0.1_release_master_B2479/'
    key = prefix + 'image.wic.gz'
    s3.put_object(Bucket=m.BUCKET, Key=key, Body=b'first')
    s3.put_object(Bucket=m.BUCKET, Key=key, Body=b'second')
    s3.delete_object(Bucket=m.BUCKET, Key=key)
    s3.put_object(Bucket=m.BUCKET, Key=prefix + 'partial', Body=b'partial')
    before = s3.list_object_versions(Bucket=m.BUCKET, Prefix=prefix)
    assert m.prune(s3, set()) == 0
    after = s3.list_object_versions(Bucket=m.BUCKET, Prefix=prefix)
    for field in ('Versions', 'DeleteMarkers'):
        assert {(x['Key'], x['VersionId']) for x in before.get(field, [])} == {(x['Key'], x['VersionId']) for x in after.get(field, [])}


def test_multiple_old_release_masters_do_not_consume_rolling_slots(s3):
    releases = {'3.0.0_release_master_B10', '3.0.1_release_master_B20'}
    source = Source(range(100, 125))
    source.names.update(releases)
    result = mirror(source, s3, True)
    assert len(result['builds']) == 23
    assert set(result['pinned_builds']) == releases
    assert {b['name'] for b in result['builds']} == releases | {name(n) for n in range(104, 125)}


def test_explicit_retirement_omits_stored_and_upstream_build_without_automatic_deletion(s3, monkeypatch):
    retired = '3.0.0_release_master_B2479'
    replacement = '3.0.0_release_master_B2501'
    source = Source([2487])
    source.names.update({retired, replacement})
    mirror(source, s3, True)
    source.downloads.clear()
    monkeypatch.setattr(m, 'RETIRED_BUILDS', {retired})
    result = mirror(source, s3, True)
    assert {b['name'] for b in result['builds']} == {replacement, name(2487)}
    assert result['pinned_builds'] == [replacement]
    assert not source.downloads
    # Retirement requires separately authorized deletion, never rolling pruning.
    assert m.read_json(s3, m.PREFIX + retired + '/manifest.json')['name'] == retired
    assert retired not in {b['name'] for b in m.read_json(s3, m.PREFIX + 'index-v2.json')['builds']}
