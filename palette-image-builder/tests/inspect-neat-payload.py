"""Inspect the signed SWU itself, rather than only its intermediate rootfs."""
import hashlib
import gzip
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml

ws = Path('/workspace')
swus = list((ws / 'out').glob('*.swu'))
swus = [p for p in swus if not p.name.endswith('.unsigned.swu')]
assert len(swus) == 1, swus
swu = swus[0]
manifest = json.loads(swu.with_suffix('.manifest.json').read_text())
expected_spec = yaml.safe_load(Path('/example/image.yaml').read_text())
for field in ('version', 'release', 'vendor'):
    assert manifest[field] == expected_spec[field], (field, manifest[field])
lock = json.loads(Path('/example/versions.json').read_text())
for name, expected in [('sima-neat', lock['neat']['version']),
                       ('sima-cli', lock['sima_cli']['version']),
                       ('python3-pyneat', lock['neat']['version']),
                       ('simaai-sentinel', lock['sentinel']['version'])]:
    installed = next(p for p in manifest['packages'] if p['name'] == name)
    assert installed['version'] == expected, installed
    assert installed['origin'] == 'customer', installed
    print(f'PASS: signed manifest pins {name} {expected}')
for name in ('docker.io', 'docker-cli', 'containerd', 'runc'):
    assert any(p['name'] == name for p in manifest['packages']), name
pkg = next(p for p in manifest['packages'] if p['name'] == 'pib-neat-minimal')
assert pkg['version'] == '1.0.0' and pkg['origin'] == 'customer', pkg
assert not any(p['name'] == 'pib-example-app' for p in manifest['packages'])
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    # Buffer the archive onto the container filesystem before cpio's small
    # reads; this also keeps inspection fast on macOS shared workspaces.
    local_swu = root / 'input.swu'
    with swu.open('rb') as source, local_swu.open('wb') as target:
        shutil.copyfileobj(source, target, 1024 * 1024)
    with local_swu.open('rb') as source:
        subprocess.run(['cpio', '-id', '--quiet', '--no-absolute-filenames', 'rootfs.ext4.gz'],
                       stdin=source, cwd=root, check=True)
    with gzip.open(root / 'rootfs.ext4.gz', 'rb') as source, (root / 'rootfs.ext4').open('wb') as target:
        shutil.copyfileobj(source, target)

    def read(path):
        return subprocess.run(['debugfs', '-R', f'cat {path}', str(root / 'rootfs.ext4')],
                              capture_output=True, text=True, check=True).stdout

    example = Path('/example')
    for path, expected in (
        ('/usr/bin/pib-neat-minimal', (example / 'package-root/usr/bin/pib-neat-minimal').read_text()),
        ('/etc/pib-example.conf', (example / 'overlay/etc/pib-example.conf').read_text()),
        ('/etc/systemd/system/pib-example.service', (example / 'overlay/etc/systemd/system/pib-example.service').read_text()),
        ('/etc/pib-example-build', 'PIB example post-install hook\n'),
    ):
        assert read(path) == expected, path
        print(f'PASS: signed rootfs matches example input {path}')
    link = subprocess.run(['debugfs', '-R',
        'stat /etc/systemd/system/multi-user.target.wants/pib-example.service',
        str(root / 'rootfs.ext4')], capture_output=True, text=True, check=True).stdout
    assert 'symlink' in link and 'pib-example.service' in link, link
    for unit in ('docker', 'containerd'):
        link = subprocess.run(['debugfs', '-R',
            f'stat /etc/systemd/system/multi-user.target.wants/{unit}.service',
            str(root / 'rootfs.ext4')], capture_output=True, text=True, check=True).stdout
        assert 'symlink' in link and f'{unit}.service' in link, link
        path = f'/etc/systemd/system/{unit}.service.d/data.conf'
        assert read(path) == (example / 'overlay' / path.lstrip('/')).read_text()
    for path in ('/etc/docker/daemon.json', '/etc/containerd/config.toml'):
        assert read(path) == (example / 'overlay' / path.lstrip('/')).read_text(), path
    app = subprocess.run(['debugfs', '-R', 'stat /usr/bin/pib-neat-minimal',
                          str(root / 'rootfs.ext4')], capture_output=True, text=True, check=True).stdout
    assert '0755' in app, app
    assert f'no-downgrading = "{expected_spec["version"]}"' in read('/etc/swupdate.cfg')
    assert f'VENDOR = {expected_spec["vendor"]}\n' in read('/etc/buildinfo')
    print('PASS: image spec version, release, vendor, and update policy reached the artifacts')
    assert read('/etc/swupdate/swupdate.crt') == (ws / 'keys/ca.crt').read_text()
    status = next(p for p in read('/var/lib/dpkg/status').split('\n\n')
                  if p.startswith('Package: pib-neat-minimal\n'))
    assert 'Status: install ok installed' in status and 'Version: 1.0.0' in status
    assert json.loads(read('/usr/share/pib-example/versions.json')) == lock
    assert 'DISTRO_VERSION = ' + lock['platform'] + '\n' in read('/etc/buildinfo')
    for dist, expected in [('sima_cli', lock['sima_cli']['version']), ('pyneat', lock['neat']['version'])]:
        base = '/usr/lib/python3/dist-packages' if dist == 'pyneat' else '/opt/pib-example/venv/lib/python3.13/site-packages'
        metadata = read(f'{base}/{dist}-{expected}.dist-info/METADATA')
        assert 'Version: ' + expected + '\n' in metadata, dist
    link = subprocess.run(['debugfs', '-R',
        'stat /etc/systemd/system/multi-user.target.wants/simaai-sentinel.service',
        str(root / 'rootfs.ext4')], capture_output=True, text=True, check=True).stdout
    assert 'symlink' in link and 'simaai-sentinel.service' in link, link
    binary = root / 'sentinel'
    subprocess.run(['debugfs', '-R', f'dump /usr/local/bin/simaai-sentinel {binary}',
                    str(root / 'rootfs.ext4')], check=True, capture_output=True)
    expected = next(a['sha256'] for a in lock['sentinel']['artifacts'] if a['file'] == 'simaai-sentinel')
    assert hashlib.file_digest(binary.open('rb'), 'sha256').hexdigest() == expected
    assert not any(p['name'].startswith('xfce4') for p in manifest['packages'])
    print('PASS: pinned Python distributions, Sentinel binary/service, minimal flavor, and platform identity')
    print('PASS: customer package installed; rootfs trusts the test CA')

    # Exercise the launchers from the signed payload itself. Host ARM64 or the
    # binfmt handler checked by pib doctor executes these without board hardware.
    target = root / 'target'
    target.mkdir()
    subprocess.run(['debugfs', '-R', f'rdump / {target}', str(root / 'rootfs.ext4')],
                   check=True, capture_output=True)
    def run(*args):
        return subprocess.run(['chroot', str(target), *args], check=True,
                              capture_output=True, text=True).stdout
    assert lock['sima_cli']['version'] in run('env', 'SIMA_CLI_CHECK_FOR_UPDATE=0', 'sima-cli', '--version')
    assert run('python3', '-c', 'import pyneat, importlib.metadata as m; print(m.version("pyneat"))').strip() == lock['neat']['version']
    assert lock['sentinel']['build'] in run('simaai-sentinel', '--version')
    summary = run('pib-neat-minimal')
    assert 'System PyNeat: ' + lock['neat']['version'] in summary
    assert 'Neat C++ runtime: ' + lock['neat']['version'] in summary
    assert 'Run Neat applications' in summary
    assert 'pip ' in run('python3', '-m', 'pip', '--version')
    assert 'pip ' in run('pip', '--version')
    assert 'Docker version' in run('docker', '--version')
    run('dockerd', '--validate', '--config-file=/etc/docker/daemon.json')
    assert 'containerd' in run('containerd', '--version')
    assert 'runc version' in run('runc', '--version')
    print('PASS: Docker engine/CLI, containerd and runc execute; storage config and service mount guards are present')
    assert 'No broken requirements found' in run('/opt/pib-example/venv/bin/python', '-m', 'pip', 'check')
    print('PASS: signed payload runs sima-cli, Sentinel, system Python PyNeat import, and pip dependency checks')
    ssh_unit = subprocess.run(['debugfs', '-R', 'stat /etc/systemd/system/multi-user.target.wants/ssh.service', str(root / 'rootfs.ext4')], capture_output=True, text=True, check=True).stdout
    assert 'symlink' in ssh_unit and 'ssh.service' in ssh_unit, ssh_unit
    # Check credentials without printing the stored password hashes.
    shadow = {line.split(':', 1)[0]: line.split(':')[1] for line in read('/etc/shadow').splitlines()}
    assert shadow['root'] and not shadow['root'].startswith(('!', '*')), 'root must have a usable password'
    assert shadow['sima'] and not shadow['sima'].startswith(('!', '*')), 'sima must have a usable password'
    assert 'sima' in next(line for line in read('/etc/group').splitlines() if line.startswith('sudo:')).split(':')[3].split(',')
    password_check = '''
import ctypes
from pathlib import Path
stored={s.split(':', 1)[0]: s.split(':')[1] for s in Path('/etc/shadow').read_text().splitlines()}
lib=ctypes.CDLL('libcrypt.so.1')
lib.crypt.argtypes=[ctypes.c_char_p, ctypes.c_char_p]
lib.crypt.restype=ctypes.c_char_p
for user, password in [('sima', b'edgeai'), ('root', b'root')]:
    assert lib.crypt(password, stored[user].encode()).decode() == stored[user], user
print('PASS: sima password is edgeai; root password is root')
'''
    print(run('python3', '-c', password_check).strip())
    # Host keys are generated only in this temporary inspection root, never added
    # to the image. Test a real password login against its packaged sshd/PAM.
    import os
    import stat
    import time
    (target / 'run/sshd').mkdir(parents=True, exist_ok=True)
    for name, minor in [('null', 3), ('zero', 5), ('random', 8), ('urandom', 9)]:
        node = target / 'dev' / name
        if not node.exists():
            os.mknod(node, stat.S_IFCHR | 0o666, os.makedev(1, minor))
            node.chmod(0o666)
    run('ssh-keygen', '-A')
    for user in ('sima', 'root'):
        effective = run('/usr/sbin/sshd', '-T', '-C', f'user={user},host=localhost,addr=127.0.0.1')
        for setting in ['passwordauthentication yes', 'usepam yes', 'permitrootlogin yes', 'permitemptypasswords no']:
            assert setting in effective.splitlines(), (user, setting)
    with (root / 'sshd.log').open('w+') as sshlog:
        server = subprocess.Popen(['chroot', str(target), '/usr/sbin/sshd', '-D', '-e',
                                   '-p', '2222', '-o', 'ListenAddress=127.0.0.1'],
                                  stdout=sshlog, stderr=sshlog)
        try:
            time.sleep(0.5)
            client_check = r'''
import paramiko
from pathlib import Path

def check_login(user, **auth):
    client=paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect('127.0.0.1', port=2222, username=user, look_for_keys=False, allow_agent=False, timeout=10, auth_timeout=10, **auth)
        _,out,err=client.exec_command('id -un')
        assert out.read().decode().strip() == user, err.read().decode()
        assert out.channel.recv_exit_status() == 0
    finally:
        client.close()

for user, password in [('sima', 'edgeai'), ('root', 'root')]:
    check_login(user, password=password)
    print(f'PASS: real SSH password login and shell command as {user}')

# A temporary key exercises the access path Kerrigan enrolls. This rootfs is
# discarded after inspection; no management or host keys enter the artifact.
key=paramiko.RSAKey.generate(2048)
ssh=Path('/root/.ssh')
ssh.mkdir(mode=0o700, exist_ok=True)
ssh.chmod(0o700)
authorized=ssh / 'authorized_keys'
authorized.write_text(f'{key.get_name()} {key.get_base64()} pib-inspection\n')
authorized.chmod(0o600)
check_login('root', pkey=key)
print('PASS: real root SSH public-key login for Kerrigan management')
'''
            print(run('/opt/pib-example/venv/bin/python', '-c', client_check).strip())
        except BaseException:
            sshlog.flush()
            print((root / 'sshd.log').read_text())
            raise
        finally:
            server.terminate()
            server.wait(timeout=10)
