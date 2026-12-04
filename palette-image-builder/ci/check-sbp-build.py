#!/usr/bin/env python3
"""CI: build stand-in packages through pib package with the image's own sbp.

    check-sbp-build.py LAUNCHER...    e.g. python3 host/pib, or an installed pib

The unit tests run pib package against a stand-in for sbp, and check-sbp-start.py only starts
the real one. This builds with the real one, as a user does: the launcher starts pib package,
which runs the image's sbp (elxr/pkgbuild) with the image's package configs (elxr/configs/packages),
except that stand-ins (sbp-fixture/) replace the kernel, smifb, lttng-modules, U-Boot and ATF
recipes. The stand-ins have the real recipes' shapes but build in seconds. The checks read what
reaches custom-debs/:

1. -p linux: sbp builds the kernel stand-in from PIB_KERNEL_SRC as it builds the kernel
   (simaai.makefile, bindeb-pkg) and publishes linux-image, linux-headers and linux-libc-dev
   through its reprepro repo: 6.18.3-1, a fresh volume's first number, maintained by
   sbp/setup.sh's DEBFULLNAME.
2. -p smifb: sbp fetches the smifb stand-in through PIB_GIT_MIRRORS, puts the kernel headers
   from its repo in the sysroot (their only apt source while pib package runs: sbp points
   simaai.list at REPO_PULL, its own repo) and compiles against them (simaai.makedeb; a cross
   compile on amd64): an arm64 object naming the kernel commit.
3. -p linux again: nothing is rebuilt, and custom-debs/ stays the same, byte for byte.
4. A new kernel commit: built from scratch as 6.18.3-2 (populate_build.sh seeds the kernel's
   count from BUILD), with headers naming the new commit; smifb, built for the old one, leaves.
5. A commit that breaks the build, then one that mends it: the failure changes nothing in
   custom-debs/ and uses up 3, so the kernel is 6.18.3-4.
6. -p atf: U-Boot first, carrying keys/fit-signing.crt's public key, then ATF: fip.bin packs
   SiMa.ai's OP-TEE and that U-Boot, signed with keys/rot-key.pem.

Needs Docker and the network, as pib package does: its set-up runs apt-get update, each -p linux
fetches SiMa.ai's linux-libc-dev for the uapi report (only a warning if it cannot), and on amd64
sbp downloads libc6:arm64 for the sysroot. PIB_IMAGE names the image. The check builds in a new
volume and removes it, with its container, however it ends: PIB_PACKAGE_CHECK_VOLUME names it
(default: one for this run), and the check refuses one that exists. On amd64 pib doctor runs
first, as users run it: pib package checks that the host runs arm64 programs before it builds a
module.
"""
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / 'sbp-fixture'
RELEASE = '6.18.3-modalix'  # the kernel the image installs
KERNEL = sorted((f'linux-headers-{RELEASE}', f'linux-image-{RELEASE}', 'linux-libc-dev'))
HEADER = f'usr/src/linux-headers-{RELEASE}/include/pib-fixture.h'  # names the kernel stand-in's commit
SMIFB = 'smifb-modalix'
OBJECT = f'lib/modules/{RELEASE}/extra/pib-fixture.o'  # what the smifb stand-in installs
UBOOT, ATF = 'u-boot-modalix', 'atf-modalix'
EM_AARCH64 = 183
# sbp/setup.sh exports DEBFULLNAME, and the kernel's packaging takes it for its Maintainer
BUILT_HERE = re.search(r'export DEBFULLNAME="([^"]+)"', (HERE.parent / 'sbp/setup.sh').read_text())[1]
# The image's own sbp and package configs (elxr/pkgbuild, elxr/configs/packages); stand-ins replace these
SBP_SRC = '/usr/share/pib/sbp-src'
STAND_INS = ('kernel', 'smifb', 'lttng-modules', 'u-boot', 'atf')
BOOT = ('u-boot', 'atf')  # stand-ins served through PIB_GIT_MIRRORS, like smifb
KEY_VARS = re.compile(r'^ *- ((?:FIT_SIGN_\w+|ROT_KEY)=.*)$', re.M)  # what pib package hands U-Boot and ATF
CALL_TIMEOUT = 15 * 60  # seconds; a pib call here takes well under a minute


class Failed(Exception):
    pass


def check(ok, message):
    if not ok:
        raise Failed(message)


def annotate(message):
    """A GitHub Actions error annotation: one line, so newlines are encoded."""
    print('::error::' + message.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A'), file=sys.stderr)


def git(repo, *argv):
    return subprocess.run(['git', '-C', str(repo), '-c', 'user.name=pib CI', '-c', 'user.email=pib-ci@localhost',
                           '-c', 'commit.gpgsign=false', *argv],
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, message):
    git(repo, 'add', '-A')
    git(repo, 'commit', '-q', '-m', message)
    return git(repo, 'rev-parse', 'HEAD')


def control(deb):
    out = subprocess.run(['dpkg-deb', '-f', str(deb), 'Package', 'Version', 'Maintainer'],
                         check=True, capture_output=True, text=True).stdout
    return dict(ln.split(': ', 1) for ln in out.splitlines() if ': ' in ln)


def payload(deb, path):
    """The bytes of path in deb's data."""
    data = subprocess.run(['dpkg-deb', '--fsys-tarfile', str(deb)], check=True, capture_output=True).stdout
    r = subprocess.run(['tar', '-xOf', '-', f'./{path}'], input=data, capture_output=True)
    check(r.returncode == 0, f'{deb.name} has no {path}')
    return r.stdout


def debs(ws):
    """{package: (path, control fields)} of custom-debs/."""
    out = {}
    for d in sorted((ws / 'custom-debs').glob('*.deb')):
        f = control(d)
        check(f.get('Package') not in out, f'custom-debs/ holds {f.get("Package")} twice')
        out[f.get('Package')] = (d, f)
    return out


def kernel(ws, package=f'linux-image-{RELEASE}'):
    """(path, control fields) of a kernel package in custom-debs/."""
    have = debs(ws)
    check(package in have, f'custom-debs/ holds no {package}: {sorted(have)}')
    return have[package]


def digests(ws):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ws / 'custom-debs').iterdir())}


def build(launcher, image, volume, container, tmp):
    # sbp and its package configs: the image's own, with the stand-ins in place of five recipes
    tree = tmp / 'sbp'
    tree.mkdir()
    r = subprocess.run(['docker', 'run', '--rm', '--entrypoint', 'tar', image, '-C', SBP_SRC, '-cf', '-',
                        'pkgbuild', 'configs/packages'], capture_output=True)
    check(r.returncode == 0, f'cannot copy sbp and its package configs out of {image} ({SBP_SRC}): '
          f'{r.stderr.decode(errors="replace").strip()}')
    subprocess.run(['tar', '-C', str(tree), '-xf', '-'], input=r.stdout, check=True, capture_output=True)
    packages = tree / 'configs/packages'
    check((packages / 'kernel/populate_build.sh').is_file(), f'{image} has no kernel/populate_build.sh')
    populate = (packages / 'kernel/populate_build.sh').read_bytes()  # the kernel recipe's numbering
    for d in BOOT:  # the stand-ins must take the keys in the variables the real recipes name
        real, stand_in = ((p / d / f'{d}.yaml').read_text() for p in (packages, FIXTURE / 'configs/packages'))
        check(KEY_VARS.findall(real) == KEY_VARS.findall(stand_in),
              f'{d}/{d}.yaml passes {KEY_VARS.findall(real)}, its stand-in {KEY_VARS.findall(stand_in)}')
    for d in STAND_INS:
        shutil.rmtree(packages / d, ignore_errors=True)
        shutil.copytree(FIXTURE / 'configs/packages' / d, packages / d)
    (packages / 'kernel/populate_build.sh').write_bytes(populate)
    # the kernel stand-in: a checkout on the host, as users name their own (PIB_KERNEL_SRC)
    linux = tmp / 'linux'
    shutil.copytree(FIXTURE / 'src/linux', linux)
    git(linux, 'init', '-q', '-b', 'master')
    k1 = commit(linux, 'the kernel stand-in')
    # the smifb, U-Boot and ATF stand-ins: bare mirrors of their recipes' own urls (remote.origin.url)
    heads = {}
    for name in ('smifb', *BOOT):
        src = tmp / name
        shutil.copytree(FIXTURE / 'src' / name, src)
        git(src, 'init', '-q', '-b', 'master')
        heads[name] = commit(src, f'the {name} stand-in')
        url = re.search(r'(?m)^  url: (\S+)$', (packages / name / f'{name}.yaml').read_text())[1]
        mirror = tmp / 'mirrors' / url.rsplit('/', 1)[1]
        subprocess.run(['git', 'clone', '-q', '--bare', str(src), str(mirror)], check=True, capture_output=True)
        git(mirror, 'config', 'remote.origin.url', url)
    ws = tmp / 'ws'
    ws.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(('PIB_KERNEL_', 'PIB_CONFIGS'))}
    env.update(PIB_IMAGE=image, PIB_PACKAGE_VOLUME=volume, PIB_PKGBUILD_SRC=str(tree), PIB_KERNEL_SRC=str(linux),
               PIB_GIT_MIRRORS=str(tmp / 'mirrors'))

    def pib(*argv, ok=True):
        """pib argv in the workspace, its output echoed as it comes. ok: whether it must pass or fail
        (None: either). A call that outlives CALL_TIMEOUT is stopped, with its container."""
        call = f'pib {" ".join(argv)}'
        lines, late = [], []
        print(f'::group::{call}', flush=True)
        try:
            with subprocess.Popen([*launcher, *argv], cwd=ws, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as p:
                def stop():
                    late.append(True)
                    atf = any(a.startswith('atf') for a in ','.join(argv).split(','))  # host/pib: <container>-atf
                    subprocess.run(['docker', 'rm', '-f', f'{container}-atf' if atf else container], capture_output=True)
                    p.kill()
                timer = threading.Timer(CALL_TIMEOUT, stop)
                timer.start()
                try:
                    for line in p.stdout:
                        sys.stdout.write(line)
                        sys.stdout.flush()
                        lines.append(line)
                finally:
                    timer.cancel()
                rc = p.wait()
        finally:
            print('::endgroup::', flush=True)
        check(not late, f'{call} took longer than {CALL_TIMEOUT // 60} minutes: stopped')
        if ok is not None:
            check((rc == 0) == ok, f'{call}: ' + (f'exit {rc}' if ok else 'passed, but it must fail'))
        return ''.join(lines)

    pib('init', '--flavor', 'minimal')
    pib('keys', 'fit')
    if platform.machine() in ('x86_64', 'AMD64'):
        pib('doctor', ok=None)  # arm64 emulation; pib package says so if it is still missing

    # 1. the kernel stand-in, built as the kernel is
    out = pib('package', '-p', 'linux')
    check(f'pib: kernel: PIB_KERNEL_SRC master @ {k1}' in out, f'pib package did not build {k1} from PIB_KERNEL_SRC')
    check('WARNING: the kernel package has no FIT' in out, 'pib package said nothing of the missing FIT')
    have = debs(ws)
    check(sorted(have) == KERNEL, f'custom-debs/ holds {sorted(have)}, not {KERNEL}')
    for deb, f in have.values():
        check(f.get('Version') == '6.18.3-1', f'{deb.name}: version {f.get("Version")}, not 6.18.3-1, '
              "a new volume's first")
        check(f.get('Maintainer', '').startswith(BUILT_HERE),
              f'{deb.name}: maintainer {f.get("Maintainer")!r}, not {BUILT_HERE!r} from sbp/setup.sh')
    check(k1.encode() in payload(kernel(ws, f'linux-headers-{RELEASE}')[0], HEADER),
          f'linux-headers-{RELEASE} does not name the kernel commit {k1}')

    # 2. smifb, against those headers from sbp's repo
    pib('package', '-p', 'smifb')
    have = debs(ws)
    check(SMIFB in have, f'{SMIFB} did not reach custom-debs/')
    obj = payload(have[SMIFB][0], OBJECT)
    check(obj[:4] == b'\x7fELF' and obj[4] == 2 and int.from_bytes(obj[18:20], 'little') == EM_AARCH64,
          f'{OBJECT} in {SMIFB} is not a 64-bit arm64 object')
    check(k1.encode() in obj, f"{OBJECT} was not compiled against the headers of the kernel built in step 1, "
          "from sbp's repo")

    # 3. nothing changed: nothing is rebuilt
    before = digests(ws)
    out = pib('package', '-p', 'linux')
    check('building it from scratch' not in out, 'an unchanged kernel was built again')
    check(digests(ws) == before, 'custom-debs/ changed, although nothing did')

    # 4. a new commit: built from scratch and numbered on; the module built for the old kernel leaves
    (linux / 'NEWS').write_text('a second kernel commit\n')
    k2 = commit(linux, 'a second commit')
    out = pib('package', '-p', 'linux')
    check(f'master @ {k2}' in out and 'building it from scratch' in out, f'{k2} was not built from scratch')
    version = kernel(ws)[1].get('Version')
    check(version == '6.18.3-2', f'the second kernel is {version}, not 6.18.3-2')
    check(k2.encode() in payload(kernel(ws, f'linux-headers-{RELEASE}')[0], HEADER),
          f'linux-headers-{RELEASE} does not name the new commit {k2}')
    check(SMIFB not in debs(ws), f'{SMIFB}, built for the old kernel, stayed next to the new one')

    # 5. a failed build changes nothing in custom-debs/ and uses its number up
    (linux / 'BREAK').write_text('builddeb.sh fails while this file is here\n')
    commit(linux, 'a commit that breaks the build')
    before = digests(ws)
    out = pib('package', '-p', 'linux', ok=False)
    check('sbp failed' in out, 'the broken build failed, but not in sbp')
    check(digests(ws) == before, 'a failed build changed custom-debs/')
    (linux / 'BREAK').unlink()
    commit(linux, 'mended')
    pib('package', '-p', 'linux')
    version = kernel(ws)[1].get('Version')
    check(version == '6.18.3-4', f'after a failed build the kernel is {version}, not 6.18.3-4 '
          '(3 went to the failed build)')

    # 6. ATF, after the U-Boot it packs, each signed with the workspace's own key
    rot = ws / 'keys/rot-key.pem'
    subprocess.run(['openssl', 'ecparam', '-name', 'secp384r1', '-genkey', '-noout', '-out', str(rot)],
                   check=True, capture_output=True)
    out = pib('package', '-p', 'atf')
    check('building u-boot with it' in out, 'pib package -p atf did not build U-Boot with it')
    have = debs(ws)
    check(UBOOT in have and ATF in have, f'custom-debs/ holds {sorted(have)}, not {UBOOT} and {ATF}')
    uboot = payload(have[UBOOT][0], 'boot/u-boot.bin')
    fit_pub = subprocess.run(['openssl', 'x509', '-in', str(ws / 'keys/fit-signing.crt'), '-noout', '-pubkey'],
                             check=True, capture_output=True).stdout
    check(uboot == heads['u-boot'].encode() + b'\n' + fit_pub,
          f"{UBOOT}'s u-boot.bin is not commit {heads['u-boot']} with keys/fit-signing.crt's public key")
    fip = tmp / 'fip'
    fip.mkdir()
    subprocess.run(['tar', '-C', str(fip), '-xf', '-'], input=payload(have[ATF][0], 'boot/fip.bin'),
                   check=True, capture_output=True)
    check((fip / 'bl33.bin').read_bytes() == uboot, f"{ATF}'s fip.bin does not pack the U-Boot built before it")
    check((fip / 'bl32.bin').stat().st_size > 0, f"{ATF}'s fip.bin packs no OP-TEE from SiMa.ai's repo")
    (fip / 'signed').write_bytes((fip / 'bl32.bin').read_bytes() + uboot)
    subprocess.run(['openssl', 'pkey', '-in', str(rot), '-pubout', '-out', str(fip / 'rot.pub')], check=True,
                   capture_output=True)
    r = subprocess.run(['openssl', 'dgst', '-sha384', '-verify', str(fip / 'rot.pub'), '-signature',
                        str(fip / 'fip.sig'), str(fip / 'signed')], capture_output=True)
    check(r.returncode == 0, f"{ATF}'s fip.bin is not signed with keys/rot-key.pem")


def main(launcher):
    image = os.environ.get('PIB_IMAGE')
    if not image:
        sys.exit('check-sbp-build.py: set PIB_IMAGE to the image to check')
    # Not PIB_PACKAGE_VOLUME, which users set for their own builds: the check removes its volume.
    volume = os.environ.get('PIB_PACKAGE_CHECK_VOLUME') or f'pib-package-check-{os.getpid()}'
    container = volume if volume.startswith('pib-package-') else f'pib-package-{volume}'  # as host/pib names it
    if any(subprocess.run(['docker', 'volume', 'inspect', v], capture_output=True).returncode == 0
           for v in (volume, f'{volume}-atf')):
        sys.exit(f'check-sbp-build.py: the volume {volume} or {volume}-atf exists already; the check starts from a new one '
                 'and removes it at the end: name another with PIB_PACKAGE_CHECK_VOLUME')
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so the clean-up below runs
    tmp = Path(tempfile.mkdtemp(prefix='pib-package-check-', dir=os.environ.get('RUNNER_TEMP')))
    try:
        build(launcher, image, volume, container, tmp)
    except Failed as e:
        annotate(str(e))
        return 1
    except subprocess.CalledProcessError as e:
        err = e.stderr.decode(errors='replace') if isinstance(e.stderr, bytes) else (e.stderr or '')
        annotate(f'{" ".join(map(str, e.cmd))}: exit {e.returncode}: {err.strip()}')
        return 1
    except Exception as e:  # anything else ends as an annotation too, not a bare traceback
        annotate(f'{type(e).__name__}: {e}')
        return 1
    finally:
        for v, c in ((volume, container), (f'{volume}-atf', f'{container}-atf')):  # host/pib: ATF has its own
            subprocess.run(['docker', 'rm', '-f', c], capture_output=True)
            subprocess.run(['docker', 'volume', 'rm', '-f', v], capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)
    print("pib package built the kernel, smifb, U-Boot and ATF stand-ins with the image's own sbp: "
          'numbering, module headers, rebuilds, a failed build and the boot firmware keys all check out')
    return 0


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    # pib runs in the workspace this makes: a launcher given by a relative path is taken from here
    sys.exit(main([str(Path(a).resolve()) if Path(a).is_file() else a for a in sys.argv[1:]]))
