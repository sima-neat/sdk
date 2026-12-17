"""Exact-build readiness and consistent repository snapshots."""
import gzip
import hashlib
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('readiness', Path(__file__).parents[2] / 'scripts/check-firmware-sysroots.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
IMAGE = '3.0.0_daily_develop_B1371'
VERSION = '3.0.0~git202609120138.abcdef-1371'


def package(name=m.ANCHOR, version=VERSION, **fields):
    return {'Package': name, 'Version': version, 'Architecture': 'arm64', **fields}


def test_exact_release_build_and_architecture():
    for version in ('3.0.0~git202609120138.abcdef-1372', '2.1.2~git202609120138.abcdef-1371',
                    VERSION + '0', VERSION + '+neat1'):
        assert m.available([package(version=version)], IMAGE)['status'] == 'missing'
    assert m.available([package()], IMAGE)['status'] == 'available'
    assert m.available([package()], 'unknown')['status'] == 'unknown'


@pytest.mark.parametrize('image,exact,wrong', [
    ('3.1.0_daily_develop_B1371', '3.1.0~git202609120138.abcdef-1371', VERSION),
    ('3.1.0_pre-release_master_B2254', '3.1.0~pre2254', '3.0.0~pre2254'),
    ('3.0.1_release_master_B2789', '3.0.1', '3.0.0'),
])
def test_exact_sysroot_version_across_release_lines(image, exact, wrong):
    assert m.available([package(version=wrong)], image)['status'] == 'missing'
    assert m.available([package(version=wrong), package(version=exact)], image) == {
        'status': 'available', 'version': exact,
    }


def test_dependency_chain_alternatives_and_cycles():
    anchor = package(Depends='vendor (= 2.1.1+neat1), libc6 (>= 2.36)')
    assert m.available([anchor, package('vendor', '2.1.1')], IMAGE)['status'] == 'incomplete'
    vendor = package('vendor', '2.1.1+neat1', **{'Pre-Depends': 'leaf (= 2) | fallback (= 1)'})
    assert m.available([anchor, vendor], IMAGE)['status'] == 'incomplete'
    leaf = package('fallback', '1', Depends=f'{m.ANCHOR} (= {VERSION})')
    assert m.available([anchor, vendor, leaf], IMAGE)['status'] == 'available'


def test_checks_internal_first_even_if_it_fails():
    calls = []
    def reader(url):
        calls.append(url)
        if url == m.INTERNAL:
            raise TimeoutError()
        return [package()]
    item = m.check([IMAGE], reader)['builds'][0]
    assert calls == [m.INTERNAL, m.EXTERNAL]
    assert item['internal']['status'] == 'unknown'
    assert item['external']['status'] == 'available'


def test_delayed_external_and_missing_internal():
    item = m.check([IMAGE], lambda url: [package()] if url == m.INTERNAL else [])['builds'][0]
    assert item['internal']['status'] == 'available'
    assert item['external']['status'] == 'missing'
    assert m.check([IMAGE], lambda url: [])['builds'][0]['internal']['status'] == 'missing'


def test_bad_metadata_is_unknown():
    item = m.check([IMAGE], lambda url: [package(Depends='broken (')])['builds'][0]
    assert item['internal']['status'] == 'unknown'


def fixture():
    payload = '\n\n'.join('\n'.join(f'{k}: {v}' for k, v in p.items()) for p in
                            [package(), package('foreign', '1', Architecture='amd64')])
    data = gzip.compress(payload.encode())
    release = f'Suite: agate\nSHA256:\n {hashlib.sha256(data).hexdigest()} {len(data)} {m.INDEX}\n'.encode()
    return data, release


def test_index_checksum_and_architecture_filter():
    data, release = fixture()
    records = m.read_index('http://fixture', lambda url: release if url.endswith('/Release') else data)
    assert records == [package()]
    with pytest.raises(ValueError, match='changed during check'):
        m.read_index('http://fixture', lambda url: release if url.endswith('/Release') else data + b'x')


def test_folded_dependencies():
    assert m.paragraphs('Package: example\nDepends: one (= 1),\n two (= 2)\n')[0]['Depends'] == 'one (= 1), two (= 2)'


def test_uses_immutable_by_hash_when_advertised():
    data, release = fixture()
    release = b'Acquire-By-Hash: yes\n' + release
    urls = []
    def get(url):
        urls.append(url)
        if url.endswith('/Release'):
            return release
        assert url.endswith('/by-hash/SHA256/' + hashlib.sha256(data).hexdigest())
        return data
    assert m.read_index('http://fixture', get) == [package()]
    assert len(urls) == 2


@pytest.mark.parametrize('required,candidate', [('1.0', '1.0-0'), ('1.0', '0:1.0'), ('1.01-01', '1.1-1')])
def test_debian_equivalent_dependency_versions(required, candidate):
    records = [package(Depends=f'vendor (= {required})'), package('vendor', candidate)]
    assert m.available(records, IMAGE)['status'] == 'available'


@pytest.mark.parametrize('candidate', ['1.0-1', '1:1.0', '1.0~rc1', '1.1'])
def test_debian_unequal_dependency_versions(candidate):
    records = [package(Depends='vendor (= 1.0)'), package('vendor', candidate)]
    assert m.available(records, IMAGE)['status'] == 'incomplete'


def test_equivalent_transitive_alternative_and_cycle():
    records = [package(Depends='absent (= 1) | vendor (= 1.0)'),
               package('vendor', '1.0-0', Depends='leaf (= 2.0)'),
               package('leaf', '0:2.0', Depends='vendor (= 1.0)')]
    assert m.available(records, IMAGE)['status'] == 'available'
    records.pop()
    assert m.available(records, IMAGE)['status'] == 'incomplete'


def test_all_equivalent_candidates_are_considered():
    records = [package(Depends='vendor (= 1.0)'),
               package('vendor', '1.0', Depends='missing (= 1)'),
               package('vendor', '1.0-0')]
    assert m.available(records, IMAGE)['status'] == 'available'


@pytest.mark.parametrize('failure', [OSError(), m.subprocess.TimeoutExpired('dpkg', 5), None])
def test_comparator_failure_reports_unknown(monkeypatch, failure):
    from types import SimpleNamespace
    m.versions_equal.cache_clear()
    def run(*args, **kwargs):
        if failure is not None:
            raise failure
        return SimpleNamespace(returncode=2)
    monkeypatch.setattr(m.subprocess, 'run', run)
    records = [package(Depends='vendor (= 1.0)'), package('vendor', '1.0-0')]
    report = m.check([IMAGE], lambda url: records)
    assert report['builds'][0]['internal']['status'] == 'unknown'
    assert report['builds'][0]['external']['status'] == 'unknown'


def test_comparisons_are_cached_and_literal_equality_is_fast(monkeypatch):
    from unittest.mock import Mock
    from types import SimpleNamespace
    m.versions_equal.cache_clear()
    run = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(m.subprocess, 'run', run)
    assert m.versions_equal('1.0', '1.0')
    run.assert_not_called()
    assert m.versions_equal('1.0-0', '1.0')
    assert m.versions_equal('1.0-0', '1.0')
    run.assert_called_once()
    m.versions_equal.cache_clear()


def test_master_uses_exact_pre_build_and_separate_indexes():
    master = '3.0.0_pre-release_master_B2254'
    assert m.available([package(version='3.0.0~pre2254')], master)['status'] == 'available'
    assert m.available([package(version='3.0.0~pre22540')], master)['status'] == 'missing'
    assert m.available([package(version='3.0.0~git202610190000.abcdef-2254')], master)['status'] == 'missing'
    calls = []
    def reader(url):
        calls.append(url)
        return [package(version='3.0.0~pre2254')] if url.endswith('/pre-release') else [package()]
    report = m.check([IMAGE, master], reader)
    assert len(calls) == 4
    assert all(item[where]['status'] == 'available' for item in report['builds'] for where in ('internal', 'external'))


def test_release_master_uses_official_release_sysroot():
    image = '3.0.0_release_master_B2479'
    assert m.available([package(version='3.0.0')], image)['status'] == 'available'
    assert m.available([package(version='3.0.0~pre24790')], image)['status'] == 'missing'
    calls = []
    def reader(url):
        calls.append(url)
        return [package(version='3.0.0')]
    result = m.check([image], reader)
    assert calls == ['http://sw-web.eng.sima.ai/deb/release', 'https://repo.sima.ai/elxr/deb/release']
    assert all(result['builds'][0][where]['status'] == 'available' for where in ('internal', 'external'))


def test_missing_image_report_is_a_noop(tmp_path, monkeypatch, capsys):
    report = tmp_path / 'sysroot-readiness.json'
    report.write_text('{"builds": []}')
    def no_requests(*args, **kwargs):
        raise AssertionError('index requested')
    monkeypatch.setattr(m, 'urlopen', no_requests)
    monkeypatch.setattr('sys.argv', ['check', '--image-report', str(tmp_path / 'result.json'), '--report', str(report)])
    m.main()
    assert not report.exists()
    assert 'no published image results to check' in capsys.readouterr().out


def test_malformed_image_report_still_fails(tmp_path, monkeypatch):
    image_report = tmp_path / 'result.json'
    image_report.write_text('not json')
    monkeypatch.setattr('sys.argv', ['check', '--image-report', str(image_report), '--report', str(tmp_path / 'out.json')])
    with pytest.raises(ValueError):
        m.main()
