"""assert checks for pib.cli; run: python3 pib/test_cli.py (host, no container)."""
import argparse, contextlib, hashlib, io, json, os, re, shlex, shutil, signal, socket, struct, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pib"))
import pib.cli as c
TEST_ENV = tempfile.TemporaryDirectory()
TEST_RELEASE_FILE = Path(TEST_ENV.name) / "release-absent"
TEST_CODENAME_FILE = Path(TEST_ENV.name) / "codename-absent"
c.RELEASE_FILE = TEST_RELEASE_FILE
c.CODENAME_FILE = TEST_CODENAME_FILE
os.environ.pop("PIB_SIMA_APT_URL", None)
for v in ("SIMA_RELEASE", "PIB_UID", "PIB_GID", "PIB_CREDENTIALS", "PIB_AIC_LICENSE", "PIB_AICTOOL", *c.AIC_CFGS):
    os.environ.pop(v, None)

def dies(fn, *a, **k):
    try:
        fn(*a, **k)
    except SystemExit as e:
        return str(e.code)
    raise AssertionError("did not die")

# built()/discard(): stem anchoring
with tempfile.TemporaryDirectory() as t:
    out = Path(t)
    names = ["elxr-minimal-modalix-3.0.0.1-agate-arm64-boot0.be",
             "elxr-minimal-modalix-3.0.0.1-agate-arm64.swu",
             "elxr-minimal-modalix-3.0.0.1-agate-arm64.img",
             "elxr-palette-modalix-3.0.0.1-agate-arm64-boot0.be",      # other flavor, same version
             "elxr-minimal-modalix-3.0.0.1+dev-agate-arm64-boot0.be",  # dev build
             "elxr-minimal-modalix-3.0.0.1+dev-agate-arm64.swu",
             "elxr-minimal-modalix-3.0.0.10-agate-arm64-boot0.be",     # longer build number
             "SHA256SUMS"]
    for n in names: (out / n).write_text("x")
    (out / "elxr-minimal-modalix-3.0.0.1-agate-arm64-dir").mkdir()
    stem = "elxr-minimal-modalix-3.0.0.1-"
    assert [p.name for p in c.built(out, stem, r"-boot0\.be")] == [names[0]]
    assert [p.name for p in c.built(out, stem, r"\.swu")] == [names[1]]
    assert [p.name for p in c.built(out, "elxr-minimal-modalix-3.0.0.1+dev-", r"\.swu")] == [names[5]]
    assert c.built(out, "elxr-minimal-modalix-9.9.9.9-", r"\.swu") == []
    (out / "elxr-minimal-modalix-3.0.0.1-agate-arm64.unsigned.swu").write_text("x")
    (out / "elxr-minimal-modalix-3.0.0.1-agate-arm64.img.gz").write_text("x")
    (out / "elxr-minimal-modalix-3.0.0.1-agate-arm64-boot.vfat").write_text("x")
    (out / "elxr-minimal-modalix-3.0.0.1-agate-arm64-boot.vfat.gz").write_text("x")
    assert [p.name for p in c.built(out, stem, r"\.swu")] == [names[1]], "unsigned.swu is not .swu"
    assert len(c.built(out, stem)) == 7, [p.name for p in c.built(out, stem)]
    c.write_sums(out)
    assert "boot.vfat" in (out / "SHA256SUMS").read_text()
    c.discard(out, stem)
    sums = (out / "SHA256SUMS").read_text()
    assert stem + "agate" not in sums and "elxr-palette-modalix-3.0.0.1-agate-arm64-boot0.be" in sums, sums
    left = sorted(p.name for p in out.iterdir())
    assert left == sorted([names[3], names[4], names[5], names[6], "SHA256SUMS",
                           "elxr-minimal-modalix-3.0.0.1-agate-arm64-dir"]), left
    c.discard(out, "nomatch-"); assert sorted(p.name for p in out.iterdir()) == left
    c.discard(out, "elxr-minimal-modalix-3.0.0.1+dev-")
    assert sorted(p.name for p in out.iterdir()) == sorted([names[3], names[6], "SHA256SUMS",
                           "elxr-minimal-modalix-3.0.0.1-agate-arm64-dir"])

# subj(): CN with / or \ refused, plain CN accepted
assert c.subj("Acme Ltd", "SWU CA") == "/CN=Acme Ltd SWU CA"
assert "must not contain" in dies(c.subj, "Acme/Products", "SWU CA")
assert "must not contain" in dies(c.subj, "Acme\\x", "SWU CA")
assert "must not contain" in dies(c.subj, "a+b", "SWU CA")
assert c.subj("", "SWU CA") == "/CN= SWU CA"

# load_config(): bad YAML, non-mapping, field types (exact text), version rule, trailing newline
with tempfile.TemporaryDirectory() as t:
    ws, good = Path(t), "target: modalix\nrelease: 3.0.0\n"
    G = "base: minimal\n" + good + "version: 3.0.0.1\n"
    for body, msg in (("base: 1\n" + good + "version: 3.0.0.1\n", "base must be text"),
                      (G + "hooks: x\n", "hooks must be a list"), (G + "slots: [a]\n", "slots must be text or a number"),
                      (G + "troot: {boot0: b}\n", "unknown field troot")):
        (ws / "image.yaml").write_text(body); assert dies(c.load_config, ws) == "pib: image.yaml: " + msg, body
    for body, msg in (("base: [", "not valid YAML"), ("- a\n", "must hold a mapping"),
                      ("base: minimal\n" + good + 'version: "3.0.0.1\\n"\n', "must be 3.0.0.<build>"),
                      (G + "hooks: [1]\n", "hooks must be a list of script file names")):
        (ws / "image.yaml").write_text(body); assert msg in dies(c.load_config, ws), body
    for k in ("base", "target", "release", "version"):  # null is unset, not a value
        (ws / "image.yaml").write_text(re.sub(rf"^{k}: .*$", f"{k}:", G, flags=re.M))
        assert dies(c.load_config, ws) == f"pib: image.yaml lacks {k}", k
    (ws / "image.yaml").write_text(G)
    assert c.load_config(ws)["version"] == "3.0.0.1"
    # ws_yaml() (pib sign, pib verify) checks the fields too, without the required ones
    cwd = os.getcwd(); os.chdir(ws)
    try:
        for body, msg in (("signing: keys/ca.crt\n", "signing must be a mapping"),
                          ("encryption: k\n", "encryption must be a mapping"), ("troot: 1\n", "unknown field troot"),
                          ("signing: {ca: 5}\n", "signing values must be file names"), ("debs: {key: true}\n", "debs values must be file names"),
                          ("encryption: {key: 5}\n", "encryption values must be file names"), ("swu: {script: [a]}\n", "swu values must be file names")):
            (ws / "image.yaml").write_text(body); assert dies(c.ws_yaml) == "pib: image.yaml: " + msg, body
        (ws / "image.yaml").write_text("version: 3.0.0.1\nsigning:\n"); assert c.ws_yaml() == {"version": "3.0.0.1", "signing": None}
        (ws / "image.yaml").unlink(); assert c.ws_yaml() == {}
    finally:
        os.chdir(cwd)

# cmd_init(): --release validated; --configs copies the named directory itself
with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    cfgdir = t / "mycfgs"                      # not named "configs"
    (cfgdir / "images").mkdir(parents=True)
    (cfgdir / "images/image-minimal-modalix.yaml").write_text("version: 3.0.0\n")
    (cfgdir / "images/marker").write_text("mine")
    a = argparse.Namespace(dir=str(t / "ws"), flavor="minimal", target="modalix",
                           release="3.0", configs=str(cfgdir))
    assert "must be numeric" in dies(c.cmd_init, a)
    a.release = "3.0.0a"; assert "must be numeric" in dies(c.cmd_init, a)
    a.release = None; assert "--release or SIMA_RELEASE is required" in dies(c.cmd_init, a)
    a.release = "3.0.0"
    # --configs pointing at a dir named configs still works; an existing .gitignore is kept
    a2 = argparse.Namespace(dir=str(t / "ws2"), flavor="minimal", target="modalix", release="3.0.0",
                            configs=str(t / "repo/configs"))
    (t / "repo/configs/images").mkdir(parents=True)
    (t / "repo/configs/images/image-minimal-modalix.yaml").write_text("version: 3.0.0\n")
    (t / "ws2").mkdir(); (t / "ws2/.gitignore").write_text("mine\n")
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        c.cmd_init(a); c.cmd_init(a2)
    assert (t / "ws/configs/images/marker").read_text() == "mine", "copied the named configs dir"
    assert (t / "ws/image.yaml").read_text().startswith("base: minimal")
    assert "image.yaml exists" in dies(c.cmd_init, a)
    assert (t / "ws2/configs/images/image-minimal-modalix.yaml").is_file()
    assert (t / "ws/.gitignore").read_text() == c.GITIGNORE and "keys/*.key" in c.GITIGNORE
    # no --release: SIMA_RELEASE (the container's) gives release and version <release>.1
    a3 = argparse.Namespace(dir=str(t / "ws4"), flavor="minimal", target="modalix", release=None, configs=str(cfgdir))
    os.environ["SIMA_RELEASE"] = "3.0.0"
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            c.cmd_init(a3)
        y = c.load_config(t / "ws4")
        assert (y["release"], y["version"]) == ("3.0.0", "3.0.0.1"), y
        os.environ["SIMA_RELEASE"] = "3.1.0"
        assert "image.yaml release 3.0.0 != container release 3.1.0" in dies(c.load_config, t / "ws4")
    finally:
        os.environ.pop("SIMA_RELEASE")
    # in the container /etc/pib-release is the release, even when SIMA_RELEASE is unset or says otherwise
    c.RELEASE_FILE = t / "pib-release"; c.RELEASE_FILE.write_text("3.1.0\n")
    try:
        assert "image.yaml release 3.0.0 != container release 3.1.0" in dies(c.load_config, t / "ws4")
        os.environ["SIMA_RELEASE"] = "3.0.0"
        assert "image.yaml release 3.0.0 != container release 3.1.0" in dies(c.load_config, t / "ws4")
    finally:
        os.environ.pop("SIMA_RELEASE"); c.RELEASE_FILE = TEST_RELEASE_FILE
    assert (t / "ws2/.gitignore").read_text() == "mine\n" + c.GITIGNORE.split("\n", 1)[1], \
        "an existing .gitignore keeps its lines and gains pib's"
    assert "reference config" in dies(c.cmd_init, argparse.Namespace(
        dir=str(t / "ws3"), flavor="palette", target="modalix", release="3.0.0", configs=str(cfgdir)))

# cmd_verify --manifest error paths need a bundle; covered in the container run.

# pib verify --ik/--rotpk/--fitk helpers
# a stand-in aictool: GCM per line under IK with a test nonce, the IVapos line in clear; cfgs not the real ones
AIC_STUB = (b"#!/usr/bin/python3\nimport hashlib, re, sys\n"
            b"from cryptography.hazmat.primitives.ciphers.aead import AESGCM\n"
            b"a = sys.argv[1:]; cfg = ''.join(open(a[i + 1]).read() for i, x in enumerate(a) if x == '-f')\n"
            b"v = lambda k: re.search(k + r'\\s*=\\s*(\\w+)', cfg)[1]\n"
            b"line, tag, ivpos, ik = int(v('CLL')), int(v('MAClen')), int(v('IVapos')), bytes.fromhex(v('IK')[2:])\n"
            b"iv = bytes.fromhex(a[a.index('--define') + 1].split('=0x')[1]); src = open(a[a.index('-s') + 1], 'rb').read()\n"
            b"open(a[a.index('-o') + 1], 'wb').write(b''.join(iv.ljust(line + tag, b'\\xee') if n == ivpos else AESGCM(ik).encrypt(\n"
            b"    hashlib.sha256(iv + n.to_bytes(4, 'big')).digest()[:12], src[n * line:(n + 1) * line], None)\n"
            b"    for n in range(len(src) // line)))\n")
AIC = (b"licensekey = 0ab", AIC_STUB, {"dss_semc_aic_hw.cfg": b"CLL     = 32\nMAClen  = 16\n",
                                      "dss_semc_aic_sw.cfg": b"Region = 2\n", "dss_semc_aic_sw_app_0.cfg": b"IVapos  = 3\n"})
def aic(plain, key, iv=bytes(range(1, 9))):
    """plain as the stand-in aictool encrypts it."""
    with tempfile.TemporaryDirectory() as t:
        t = Path(t); (t / "keys.cfg").write_text(f"IK = 0x{key.hex()}\n"); (t / "p").write_bytes(plain)
        return c.aic_runner(t, *AIC)("dss_semc_aic_sw_app_0.cfg", t / "p", t / "o", "--define", f"IVa=0x{iv.hex()}")
K, H = bytes(range(16)), bytes(range(32))
plain = bytearray(32 * 12); plain[200:240] = c.ROTPK_SLOT + H
be = aic(plain, K)
assert c.boot0_rotpk(be, K, *AIC) == (12, H.hex())
assert "line 0 does not open" in dies(c.boot0_rotpk, be, bytes(16), *AIC)
assert "line 5 does not open" in dies(c.boot0_rotpk, be[:250] + bytes([be[250] ^ 1]) + be[251:], K, *AIC)
for b in (b"", be[:48 * 4], be[:-1]):  # empty, up to the IV line, a cut line
    assert "not whole 48-byte aictool lines" in dies(c.boot0_rotpk, b, K, *AIC)
assert "holds 0 ROTPK slots" in dies(c.boot0_rotpk, aic(bytes(32 * 12), K), K, *AIC)
plain[20:28] = c.ROTPK_SLOT
assert "holds 2 ROTPK slots" in dies(c.boot0_rotpk, aic(plain, K), K, *AIC)
assert "aictool's cfgs set no CLL" in dies(c.boot0_rotpk, be, K, AIC[0], AIC[1], {**AIC[2], "dss_semc_aic_hw.cfg": b"MAClen = 16\n"})
assert c.aic_cfg(b"# CLL = 9\n  CLL=0x40 \r\n", "CLL") == 64
real_uname = os.uname  # --ik needs aictool: x86-64 and every PIB_AIC_* input, else a plain verify reports it
os.uname = lambda: argparse.Namespace(machine="aarch64")
assert c.aic_missing() == "aictool needs an x86-64 host"
os.uname = lambda: argparse.Namespace(machine="x86_64")
assert c.aic_missing() == "set PIB_AIC_LICENSE, PIB_AICTOOL, " + ", ".join(c.AIC_CFGS)
with tempfile.TemporaryDirectory() as t:
    t = Path(t); (t / "boot0.be").write_bytes(be); (t / "sw-description").write_text("{}"); (t / "ik").write_text(K.hex())
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        c.check_keys(argparse.Namespace(ik=str(t / "ik"), rotpk=None, fitk=None, defaults=True), t)
    assert out.getvalue() == "pib: IK: cannot validate, set PIB_AIC_LICENSE, PIB_AICTOOL, " + ", ".join(c.AIC_CFGS) + "\n"
    assert "--ik checks boot0.be with aictool: set PIB_AIC_LICENSE" in dies(
        c.check_keys, argparse.Namespace(ik=str(t / "ik"), rotpk=None, fitk=None), t)
with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    real_aic = c.AIC_LICENSE_SHA256, c.AICTOOL_SHA256, c.AIC_CFGS  # verify below runs the stand-in aictool
    c.AIC_LICENSE_SHA256, c.AICTOOL_SHA256 = (hashlib.sha256(x).hexdigest() for x in AIC[:2])
    c.AIC_CFGS = {v: (n, hashlib.sha256(AIC[2][n]).hexdigest()) for v, (n, _) in real_aic[2].items()}
    for v, n, data in (("PIB_AIC_LICENSE", "aic.lic", AIC[0]), ("PIB_AICTOOL", "aictool", AIC[1]),
                       *((v, n, AIC[2][n]) for v, (n, _) in c.AIC_CFGS.items())):
        (t / n).write_bytes(data); os.environ[v] = str(t / n)
    for name, text in (("ok", "0F" * 16 + "\n"), ("short", "0f" * 15), ("long", "0f" * 17), ("nothex", "zz" * 16), ("empty", "")):
        (t / name).write_text(text)
    assert c.read_ik(t / "ok") == bytes([15] * 16)
    for name in ("short", "long", "nothex", "empty"):
        assert "must hold one 128-bit key" in dies(c.read_ik, t / name), name
    assert "cannot read it" in dies(c.read_ik, t / "absent")
    subprocess.run(["openssl", "ecparam", "-name", "secp384r1", "-genkey", "-noout", "-out", t / "rot.pem"], check=True)
    subprocess.run(["openssl", "pkey", "-in", t / "rot.pem", "-pubout", "-out", t / "pub.pem"], check=True)
    der = subprocess.run(["openssl", "pkey", "-in", t / "rot.pem", "-pubout", "-outform", "DER"], capture_output=True, check=True).stdout
    want = hashlib.sha256(der).hexdigest()
    assert c.rot_anchor(str(t / "rot.pem")) == c.rot_anchor(str(t / "pub.pem")) == c.rot_anchor(want.upper()) == want
    for bad in (want[:-1], str(t / "ok"), str(t / "absent")):
        assert "neither a ROTPK" in dies(c.rot_anchor, bad), bad
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", t / "f.key",
                    "-out", t / "f.crt", "-subj", "/CN=f", "-days", "1"], check=True, capture_output=True)
    mod = subprocess.run(["openssl", "rsa", "-in", t / "f.key", "-noout", "-modulus"], capture_output=True, text=True).stdout
    assert c.fit_modulus(str(t / "f.crt")) == bytes.fromhex(mod.split("=")[1])
    for bad in ("rot.pem", "ok", "absent"):  # an EC key, not a certificate, no file
        assert "not a readable RSA certificate" in dies(c.fit_modulus, str(t / bad)), bad
    # key flags alone check only those keys: an unsigned bundle passes --ik, fails with --ca
    (t / "b").mkdir()
    for n, data in (("sw-description", b"x"), ("sw-description.sig", b"junk"), ("boot0.be", be)):
        (t / "b" / n).write_bytes(data)
    with open(t / "u.swu", "wb") as f:
        subprocess.run(["cpio", "-o", "-H", "newc", "--quiet"], input=b"sw-description\nsw-description.sig\nboot0.be\n",
                       stdout=f, cwd=t / "b", check=True)
    (t / "ik").write_text(K.hex())
    (t / "wrong").write_text(bytes(16).hex())
    def keys_only(**k):
        c.cmd_verify(argparse.Namespace(**{"swu": str(t / "u.swu"), "ca": None, "manifest": None,
                                           "ik": None, "rotpk": None, "fitk": None, **k}))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        keys_only(ik=str(t / "ik"))
    assert "pib: IK: boot0.be opens" in out.getvalue() and "key checks passed; signature and artifacts not checked" in out.getvalue()
    assert " OK" not in out.getvalue(), out.getvalue()
    assert dies(keys_only, ca=str(t / "absent.crt")) == f"pib: {t / 'absent.crt'} is missing", "no hint to pass --ca"
    assert "pib: ROT:" not in out.getvalue() and "cannot validate" not in out.getvalue(), out.getvalue()
    assert "line 0 does not open" in dies(keys_only, ik=str(t / "wrong"))
    assert "does not verify against" in dies(keys_only, ik=str(t / "ik"), ca=str(t / "f.crt"))
    assert "boot.vfat.gz is not plain gzip" in dies(keys_only, rotpk=want)
    # no flags: the OTA chain must verify; securepalette also checks keys/ in boot order, skipping a missing key
    (t / "ws/keys").mkdir(parents=True)
    cwd = os.getcwd(); os.chdir(t / "ws")
    try:
        def plain(swu="u.swu"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                try:
                    c.cmd_verify(argparse.Namespace(swu=str(t / swu), ca=None, manifest=None))
                except SystemExit as e:
                    return out.getvalue().splitlines() + [f"DIE {e.code}"]
            return out.getvalue().splitlines()
        assert plain() == ["DIE pib: keys/ca.crt is missing: pass --ca or set signing.ca in image.yaml"]
        shutil.copy(t / "wrong", "keys/troot-image.key"); shutil.copy(t / "f.crt", "keys/fit-signing.crt")
        shutil.copy(t / "f.crt", "keys/ca.crt")
        got = plain()  # minimal/palette may keep SiMa.ai's U-Boot: its keys/ are not checked
        assert len(got) == 1 and got[0].startswith("DIE pib: signature does not verify against keys/ca.crt"), got
        Path("image.yaml").write_text("base: securepalette\n")
        for f in ("troot-image.key", "fit-signing.crt", "ca.crt"):
            os.remove(f"keys/{f}")
        assert plain() == ["pib: IK: cannot validate, keys/troot-image.key is missing",
                           "pib: ROT: cannot validate, keys/rot-key.pem is missing",
                           "pib: FIT: cannot validate, keys/fit-signing.crt is missing",
                           "DIE pib: keys/ca.crt is missing: pass --ca or set signing.ca in image.yaml"]
        shutil.copy(t / "ik", "keys/troot-image.key")
        got = plain()
        assert got[0].startswith("pib: IK: boot0.be opens with keys/troot-image.key: 12 lines") and len(got) == 4, got
        shutil.copy(t / "wrong", "keys/troot-image.key")
        got = plain(); assert got[-1].startswith("DIE ") and "line 0 does not open" in got[-1], got
        shutil.copy(t / "ik", "keys/troot-image.key"); shutil.copy(t / "f.crt", "keys/ca.crt")
        assert plain()[-1].startswith("DIE pib: signature does not verify against keys/ca.crt")  # a key present is checked
        # an encrypted boot partition: ROT and FIT reported, the signature still checked
        # marked in sw-description, even when the ciphertext starts like gzip
        (t / "b/boot.vfat.gz").write_bytes(b"\x1f\x8b" + bytes(30))
        (t / "b/sw-description").write_text('images: ({ filename = "boot.vfat.gz"; encrypted = true; });')
        with open(t / "e.swu", "wb") as f:
            subprocess.run(["cpio", "-o", "-H", "newc", "--quiet"], input=b"sw-description\nsw-description.sig\nboot0.be\nboot.vfat.gz\n",
                           stdout=f, cwd=t / "b", check=True)
        shutil.copy(t / "rot.pem", "keys/rot-key.pem"); shutil.copy(t / "f.crt", "keys/fit-signing.crt")
        got = plain("e.swu")
        assert got[1:3] == ["pib: ROT: cannot validate, boot.vfat.gz is encrypted",
                            "pib: FIT: cannot validate, boot.vfat.gz is encrypted"] and len(got) == 4 \
            and got[3].startswith("DIE pib: signature does not verify against keys/ca.crt"), got
        (t / "b/sw-description").write_text('images: ({ filename = "boot.vfat.gz"; });')  # unmarked: ROT is checked
        with open(t / "e.swu", "wb") as f:
            subprocess.run(["cpio", "-o", "-H", "newc", "--quiet"], input=b"sw-description\nsw-description.sig\nboot0.be\nboot.vfat.gz\n",
                           stdout=f, cwd=t / "b", check=True)
        got = plain("e.swu"); assert len(got) == 2 and "boot.vfat.gz is not plain gzip" in got[1], got
    finally:
        os.chdir(cwd)
        c.AIC_LICENSE_SHA256, c.AICTOOL_SHA256, c.AIC_CFGS = real_aic
        for v in ("PIB_AIC_LICENSE", "PIB_AICTOOL", *c.AIC_CFGS):
            os.environ.pop(v)
        os.uname = real_uname

# chown(): a file already owned by PIB_UID/GID is left alone, so its setuid bit survives
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "helper"; f.write_text("x"); f.chmod(0o4755)
    os.environ["PIB_UID"], os.environ["PIB_GID"] = str(os.getuid()), str(os.getgid())
    c.chown(d)
    assert f.stat().st_mode & 0o4000, "setuid bit lost"
    del os.environ["PIB_UID"], os.environ["PIB_GID"]

# strip_comments / artifacts: comments ignored, // inside a string kept
desc = ('software = { version = "3.0.0.1"; images = (\n'
        '  { filename = "a.img"; sha256 = "AA"; },  // { filename = "gone"; sha256 = "x"; }\n'
        '  # { filename = "gone2"; sha256 = "x"; }\n'
        '  { filename = "http://h/b.img"; sha256 = "bb"; } ); }')
assert list(c.artifacts(desc)) == [("a.img", "aa"), ("http://h/b.img", "bb")], list(c.artifacts(desc))

# components(): source packages in an SBOM are not installed packages
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "s.cdx.json"
    f.write_text(json.dumps({"components": [
        {"name": "bash", "version": "5", "purl": "pkg:deb/debian/bash@5?arch=arm64"},
        {"name": "bash", "version": "5", "purl": "pkg:deb/debian/bash@5?arch=source"},
        {"name": "src-only", "version": "1", "purl": "pkg:deb/debian/src-only@1?arch=source"}]}))
    assert c.components(f) == {"bash": "5"}, c.components(f)

# check_issued: a missing file is named, not blamed on the CA
assert "nope.crt not found" in dies(c.check_issued, "nope.crt", "nope.crt")

# sign / verify round trip, tampering, +dev suffix, missing bundle
with tempfile.TemporaryDirectory() as d:
    t = Path(d); here = os.getcwd(); os.chdir(t)
    try:
        c.gen_keys(t / "keys", algo="ec", cn="T")
        assert (t / "keys/ca.key").stat().st_mode & 0o777 == 0o600
        c.gen_deb_key(t / "keys")
        assert (t / "keys/debs-signing.secret.asc").stat().st_mode & 0o777 == 0o600
        src = t / "src"; src.mkdir()
        (src / "boot0.be").write_text("b")
        (src / "sw-description").write_text(
            'software = { version = "3.0.0.1"; hardware-compatibility = ["1"];\n'
            f' images = ( {{ filename = "boot0.be"; sha256 = "{c.sha256(src / "boot0.be")}"; }} ); }}')
        c.write_swu(["sw-description", "boot0.be"], src, t / "u.swu")
        def sign(swu, out, dev=False, encrypt=False):
            c.cmd_sign(argparse.Namespace(swu=str(swu), out=str(out), dev=dev, key=str(t / "keys/swu-signing.key"),
                                          cert=str(t / "keys/swu-signing.crt"), pkcs11=None, encrypt=encrypt,
                                          aes_key=str(t / "keys/payload.key") if encrypt else None))
        def version(swu):
            with tempfile.TemporaryDirectory() as x:
                c.read_swu(swu, x)
                return re.search(r'version = "([^"]*)"', (Path(x) / "sw-description").read_text())[1]
        def verify(swu):
            c.cmd_verify(argparse.Namespace(swu=str(swu), ca=str(t / "keys/ca.crt"), manifest=None))
        sign(t / "u.swu", t / "s.swu")
        verify(t / "s.swu")
        sign(t / "u.swu", t / "d1.swu", dev=True); sign(t / "d1.swu", t / "d2.swu", dev=True)
        assert version(t / "d1.swu") == version(t / "d2.swu") == "3.0.0.1+dev", version(t / "d2.swu")
        # a bundle from an older pib (-dev): still refused, and --dev rewrites it to +dev
        old = (src / "sw-description").read_text()
        (src / "sw-description").write_text(old.replace('"3.0.0.1"', '"3.0.0.1-dev"'))
        c.write_swu(["sw-description", "boot0.be"], src, t / "o.swu")
        (src / "sw-description").write_text(old)
        assert "was built with --dev" in dies(sign, t / "o.swu", t / "x.swu")
        sign(t / "o.swu", t / "o2.swu", dev=True)
        assert version(t / "o2.swu") == "3.0.0.1+dev", version(t / "o2.swu")
        assert "not found" in dies(sign, t / "missing.swu", t / "x.swu")
        # payload encryption: key file checks, round trip, sha256 over the ciphertext, no double encryption
        c.gen_payload_key(t / "keys")
        assert (t / "keys/payload.key").stat().st_mode & 0o777 == 0o600
        assert "exists" in dies(c.gen_payload_key, t / "keys")
        (t / "bad.key").write_text("nothex\n")
        assert "must hold" in dies(c.read_aes_key, t / "bad.key")
        assert "not found" in dies(c.read_aes_key, t / "none.key")
        assert "has none of" in dies(sign, t / "u.swu", t / "e0.swu", encrypt=True)
        (src / "rootfs.ext4.gz").write_bytes(os.urandom(1000))
        (src / "boot.vfat.gz").write_bytes(os.urandom(37))
        (src / "sw-description").write_text(
            'software = { version = "3.0.0.1"; hardware-compatibility = ["1"]; update = { full = { images = (\n'
            + "".join(f' {{\n\t\tfilename = "{n}";\n\t\tsha256 = "{c.sha256(src / n)}";\n }},\n'
                      for n in ("rootfs.ext4.gz", "boot.vfat.gz"))
            + f' {{ filename = "boot0.be"; sha256 = "{c.sha256(src / "boot0.be")}"; }} ); }}; }}; }}')
        plain_rootfs = (src / "rootfs.ext4.gz").read_bytes()
        c.write_swu(["sw-description", "boot0.be", "rootfs.ext4.gz", "boot.vfat.gz"], src, t / "p.swu")
        sign(t / "p.swu", t / "e.swu", encrypt=True)
        verify(t / "e.swu")
        with tempfile.TemporaryDirectory() as x:
            c.read_swu(t / "e.swu", x)
            desc = (Path(x) / "sw-description").read_text()
            assert desc.count("encrypted = true;") == 2 and desc.count("ivt = ") == 2, desc
            ivt = re.search(r'filename = "rootfs.ext4.gz";\s*encrypted = true;\s*ivt = "([0-9a-f]{32})"', desc)[1]
            assert (Path(x) / "boot0.be").read_text() == "b", "boot0.be must stay plain"
            enc = Path(x) / "rootfs.ext4.gz"
            assert enc.read_bytes() != plain_rootfs
            dec = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-K", c.read_aes_key(t / "keys/payload.key"),
                                  "-iv", ivt, "-in", enc], capture_output=True, check=True).stdout
            assert dec == plain_rootfs, "round trip"
        assert "already encrypted" in dies(sign, t / "e.swu", t / "e2.swu", encrypt=True)
        with tempfile.TemporaryDirectory() as x:   # a changed member no longer matches the signed sha256
            c.read_swu(t / "s.swu", x); (Path(x) / "boot0.be").write_text("evil")
            c.write_swu(["sw-description", "sw-description.sig", "boot0.be"], x, t / "bad.swu")
        assert "does not match its signed sha256" in dies(verify, t / "bad.swu")
        # encryption refuses a member whose entry it cannot mark (here inside a nested block)
        (src / "sw-description").write_text(
            'software = { version = "3.0.0.1"; images = ( { filename = "rootfs.ext4.gz";\n'
            ' properties = { x = "y"; }; sha256 = "s"; } ); }')
        c.write_swu(["sw-description", "rootfs.ext4.gz"], src, t / "n.swu")
        assert "cannot find the sw-description entry of rootfs.ext4.gz" in dies(sign, t / "n.swu", t / "n2.swu", encrypt=True)
        assert not (t / "n2.swu").exists()
        (src / "sw-description").write_text(   # filename not first on its line: still marked
            'software = { version = "3.0.0.1"; images = ( { filename = "rootfs.ext4.gz"; sha256 = "s"; } ); }')
        c.write_swu(["sw-description", "rootfs.ext4.gz"], src, t / "n.swu")
        sign(t / "n.swu", t / "n3.swu", encrypt=True)
        with tempfile.TemporaryDirectory() as x:
            c.read_swu(t / "n3.swu", x); one = (Path(x) / "sw-description").read_text()
            assert re.search(r'filename = "rootfs.ext4.gz";\s*encrypted = true;\s*ivt = "[0-9a-f]{32}";', one), one
            assert c.sha256(Path(x) / "rootfs.ext4.gz") in one
        # pib sign: a CA named in image.yaml must exist; with none named a missing keys/ca.crt only warns
        (t / "image.yaml").write_text("signing: {ca: keys/none.crt}\n")
        assert dies(sign, t / "u.swu", t / "x.swu") == "pib: keys/none.crt not found"
        (t / "image.yaml").write_text("signing: {ca: keys/ca.crt}\n"); sign(t / "u.swu", t / "x.swu")
        (t / "image.yaml").unlink()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            sign(t / "u.swu", t / "x.swu")        # cwd t: keys/ca.crt exists, so no warning
        assert err.getvalue() == "", err.getvalue()
        os.rename(t / "keys/ca.crt", t / "keys/ca.off")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            sign(t / "u.swu", t / "x.swu")        # none named, none there: a warning, and it signs
        os.rename(t / "keys/ca.off", t / "keys/ca.crt")
        assert "keys/ca.crt not found; not checking" in err.getvalue(), err.getvalue()
        # pib sign refusals: a --dev bundle without --dev, a leaf from another CA, no key or cert
        assert "was built with --dev" in dies(sign, t / "d1.swu", t / "x.swu")
        c.gen_keys(t / "k3", algo="ec", cn="Other")
        other = argparse.Namespace(swu=str(t / "u.swu"), out=str(t / "x.swu"), dev=False, key=str(t / "k3/swu-signing.key"),
                                   cert=str(t / "k3/swu-signing.crt"), pkcs11=None, encrypt=False, aes_key=None)
        assert dies(c.cmd_sign, other) == f"pib: {t}/k3/swu-signing.crt is not issued by keys/ca.crt; the board would reject the bundle"
        for v in ("SWU_SIGNING_KEY", "SWU_SIGNING_CERT"): os.environ.pop(v, None)
        for key, cert in ((None, None), (str(t / "keys/swu-signing.key"), None), (None, str(t / "keys/swu-signing.crt"))):
            assert dies(c.cmd_sign, argparse.Namespace(**{**vars(other), "key": key, "cert": cert})) == \
                "pib: need --cert and --key (or --pkcs11), or --dev", (key, cert)
        # pib verify refusals
        def bundle(desc, files, name, signed=True):
            b = t / "b"; shutil.rmtree(b, ignore_errors=True); b.mkdir()
            (b / "sw-description").write_text(desc)
            for n, body in files.items(): (b / n).write_text(body)
            c.write_swu(["sw-description", *files], b, t / f"{name}.unsigned.swu")
            if not signed:
                return t / f"{name}.unsigned.swu"
            c.cmd_sign(argparse.Namespace(swu=str(t / f"{name}.unsigned.swu"), out=str(t / f"{name}.swu"), dev=False,
                                          key=str(t / "keys/swu-signing.key"), cert=str(t / "keys/swu-signing.crt"),
                                          pkcs11=None, encrypt=False, aes_key=None))
            return t / f"{name}.swu"
        S0 = c.sha256(src / "boot0.be")
        def D(ver='"3.0.0.1"', compat='hardware-compatibility = ["1"];', arts=f'{{ filename = "boot0.be"; sha256 = "{S0}"; }}'):
            return f'software = {{ version = {ver}; {compat}\n images = ( {arts} ); }}'
        c.gen_keys(t / "k2", algo="ec", cn="Other")
        assert "sw-description.sig must be the second member" in dies(verify, bundle(D(), {"boot0.be": "b"}, "v0", signed=False))
        assert "does not verify against" in dies(c.cmd_verify, argparse.Namespace(
            swu=str(bundle(D(), {"boot0.be": "b"}, "v1")), ca=str(t / "k2/ca.crt"), manifest=None)), "other CA"
        for desc, files, want in ((D(ver='"3.0.0"'), {"boot0.be": "b"}, "is not numeric"),
                                  (D(ver='"3.0.0.1x"'), {"boot0.be": "b"}, "is not numeric"),
                                  (D(compat=""), {"boot0.be": "b"}, "hardware-compatibility is missing"),
                                  (D(compat="hardware-compatibility = [ ];"), {"boot0.be": "b"}, "hardware-compatibility is missing"),
                                  (D(arts=""), {"boot0.be": "b"}, "lists no artifacts"),
                                  (D(), {}, "boot0.be is referenced but not in the bundle"),
                                  (D(arts='{ filename = "boot0.be"; }'), {"boot0.be": "b"}, "boot0.be has no sha256")):
            assert want in dies(verify, bundle(desc, files, "v2")), want
        good = bundle(D(), {"boot0.be": "b"}, "v3")
        def verify_m(m):
            (t / "m.json").write_text(m)
            c.cmd_verify(argparse.Namespace(swu=str(good), ca=str(t / "keys/ca.crt"), manifest=str(t / "m.json")))
        with contextlib.redirect_stdout(io.StringIO()):
            verify_m(json.dumps({"version": "3.0.0.1", "boot0": {"sha256": S0}}))
        for m, want in (("{", "is not a pib manifest"), ("[]", "is not a pib manifest"), ('{"version": "3.0.0.1"}', "is not a pib manifest"),
                        (json.dumps({"version": "3.0.0.2", "boot0": {"sha256": S0}}), "describes version 3.0.0.2, the bundle is 3.0.0.1"),
                        (json.dumps({"version": "3.0.0.1", "boot0": {"sha256": "0" * 64}}), "boot0.be does not match the manifest")):
            assert want in dies(verify_m, m), m
        # read_swu refusals: wrong first member, paths, duplicates, links
        r = t / "r"; r.mkdir(); (r / "sw-description").write_text("x"); (r / "a").write_text("a")
        (r / "sub").mkdir(); (r / "sub/x").write_text("x"); os.symlink("/etc/passwd", r / "ln"); os.link(r / "a", r / "hl"); (r / "b").write_text("b")
        for names, want in ((["b", "sw-description"], "sw-description must be the first member"),
                            (["sw-description", "sub/x"], "is not a plain, unique file name"),
                            (["sw-description", "a", "a"], "is not a plain, unique file name"),
                            (["sw-description", "ln"], "member 'ln' is a link or not a regular file"),
                            (["sw-description", "a", "hl"], "is a link or not a regular file")):
            c.write_swu(names, r, t / "r.swu")
            with tempfile.TemporaryDirectory() as x:
                assert want in dies(c.read_swu, t / "r.swu", x), names
        (t / "empty.swu").write_bytes(b"")
        with tempfile.TemporaryDirectory() as x:
            assert "cpio failed on" in dies(c.read_swu, t / "empty.swu", x)
    finally:
        os.chdir(here)
# check_debs: tRoot is refused; ATF, and U-Boot with it, are taken (securepalette checks the ROT key later)
with tempfile.TemporaryDirectory() as d:
    ws = Path(d); (ws / c.DEBS).mkdir()
    real = c.check_deb_signature, c.run
    def debs_of(*pkgs, base="palette", dev=False):
        for f in (ws / c.DEBS).glob("*.deb"):
            f.unlink()
        for i, pkg in enumerate(pkgs):
            (ws / c.DEBS / f"{i}.deb").write_text(pkg)
        return c.check_debs(ws, {"target": "modalix", "base": base, "debs": {"key": "k"}}, dev)
    try:
        c.check_deb_signature = lambda *a: None
        c.run = lambda cmd, **k: f"Package: {Path(cmd[2]).read_text()}\nVersion: 9\nArchitecture: arm64\n"
        assert debs_of("u-boot-tools") == [("u-boot-tools", "9")]
        assert debs_of("atf-modalix") == [("atf-modalix", "9")]
        assert debs_of("u-boot-modalix", "atf-modalix") == [("u-boot-modalix", "9"), ("atf-modalix", "9")]
        assert "needs a custom atf-modalix" in dies(debs_of, "u-boot-modalix")
        for base in ("palette", "securepalette"):
            for pkg in ("troot-modalix", "troot-modalix-secure"):
                assert "tRoot comes from SiMa" in dies(debs_of, pkg, base=base), (pkg, base)
        assert debs_of("troot-modalix-pib") == [("troot-modalix-pib", "9")], "the re-key input"
        assert "tRoot comes from SiMa" in dies(debs_of, "troot-other-pib")
        assert debs_of("u-boot-modalix", "atf-modalix", base="securepalette") == \
            [("u-boot-modalix", "9"), ("atf-modalix", "9")]
        assert "needs a custom atf-modalix" in dies(debs_of, "u-boot-modalix", base="securepalette")
        # --dev keeps SiMa.ai's tRoot: the customer's ATF and U-Boot are refused before the build
        assert dies(debs_of, "u-boot-modalix", "atf-modalix", base="securepalette", dev=True).startswith(
            "pib: --dev keeps SiMa.ai's tRoot and boot keys: move atf-modalix and u-boot-modalix out of custom-debs/")
        assert "move atf-modalix out" in dies(debs_of, "atf-modalix", base="securepalette", dev=True)
        assert debs_of("atf-modalix", dev=True) == [("atf-modalix", "9")], "only securepalette re-keys"
        assert debs_of("u-boot-tools", base="securepalette", dev=True) == [("u-boot-tools", "9")]
    finally:
        c.check_deb_signature, c.run = real
with tempfile.TemporaryDirectory() as d:
    t = Path(d); deb = t / "a.deb"; deb.write_bytes(b"deb")
    (t / "mine").mkdir(); (t / "other").mkdir(); c.gen_deb_key(t / "mine"); c.gen_deb_key(t / "other")
    def sign_deb(keydir, *gpg_opts):
        with c.gpg_home() as h:
            c.gpg(h, *gpg_opts, "--import", keydir / "debs-signing.secret.asc")
            c.gpg(h, *gpg_opts, "--yes", "--detach-sign", "--output", f"{deb}.sig", deb)
    pub = t / "mine/debs-signing.asc"
    assert "a.deb is not signed: a.deb.sig not found" in dies(c.check_deb_signature, [deb], pub)
    sign_deb(t / "mine"); c.check_deb_signature([deb], pub)
    deb.write_bytes(b"deb2"); assert "not signed by the customer key" in dies(c.check_deb_signature, [deb], pub)
    deb.write_bytes(b"deb"); sign_deb(t / "other")
    assert "not signed by the customer key" in dies(c.check_deb_signature, [deb], pub), "other key"
    with c.gpg_home() as h:   # a key that expired after signing: gpg exits 0 and says VALIDSIG, not GOODSIG
        old = ["--faked-system-time", "20200101T000000!"]
        c.gpg(h, *old, "--passphrase", "", "--quick-gen-key", "old", "ed25519", "sign", "1d")
        c.gpg(h, *old, "--yes", "--detach-sign", "--output", f"{deb}.sig", deb)
        (t / "old.asc").write_text(c.gpg(h, "--armor", "--export"))
    assert "not signed by the customer key" in dies(c.check_deb_signature, [deb], t / "old.asc"), "expired key"
    both = t / "both.asc"; both.write_text(pub.read_text() + (t / "other/debs-signing.asc").read_text())
    with c.gpg_home() as h:   # two signatures in one .sig, both keys in debs.key: refused, whichever comes first
        for k in ("mine", "other"): c.gpg(h, "--import", t / k / "debs-signing.secret.asc")
        ids = [ln.split(":")[9] for ln in c.gpg(h, "--with-colons", "--list-secret-keys").splitlines() if ln.startswith("fpr:")]
        for first in ids:   # the customer key's signature first, then second
            c.gpg(h, "--yes", "--detach-sign", "-u", first, "-u", next(i for i in ids if i != first),
                  "--output", f"{deb}.sig", deb)
            assert "not signed by the customer key" in dies(c.check_deb_signature, [deb], both), "two signatures"
# kernel FIT signature: a FIT made and signed by mkimage, checked against the key mkimage wrote
if all(shutil.which(x) for x in ("mkimage", "dtc", "openssl")):
    with tempfile.TemporaryDirectory() as d:
        t = Path(d); (t / "keys").mkdir(); (t / "k.bin").write_bytes(os.urandom(5000))
        def sh(*cmd):
            subprocess.run(cmd, cwd=t, check=True, capture_output=True)
        def make(hint, *opts):
            if not (t / f"keys/{hint}.key").exists():
                sh("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"keys/{hint}.key",
                   "-out", f"keys/{hint}.crt", "-subj", "/CN=t", "-days", "1")
            (t / "t.its").write_text('/dts-v1/; / { description = "t"; #address-cells = <1>;\n'
                ' images { kernel { description = "k"; data = /incbin/("k.bin"); type = "kernel"; arch = "arm64";\n'
                '  os = "linux"; compression = "none"; load = <0x80000>; entry = <0x80000>; hash-1 { algo = "sha256"; }; }; };\n'
                ' configurations { default = "conf"; conf { description = "c"; kernel = "kernel";\n'
                '  signature-1 { algo = "sha256,rsa2048"; key-name-hint = "%s"; sign-images = "kernel"; }; }; }; };\n' % hint)
            (t / "e.dts").write_text("/dts-v1/; / { };\n")
            sh("dtc", "-O", "dtb", "-o", f"{hint}.dtb", "e.dts")
            sh("mkimage", *opts, "-f", "t.its", "-k", "keys", "-K", f"{hint}.dtb", "-r", f"{hint}.itb")
            return (t / f"{hint}.itb").read_bytes(), c.required_keys(b"junk" + (t / f"{hint}.dtb").read_bytes())
        fit, keys = make("prod")
        assert [h for h, _ in keys.values()] == ["prod"], keys
        c.fit_check(fit, keys)                                   # inline data
        ext, _ = make("prod", "-E")
        c.fit_check(ext, keys)                                   # external data (data-offset)
        bad = bytearray(fit); bad[fit.find(b"c\0", fit.find(b"conf"))] ^= 1
        assert "not signed by" in dies(c.fit_check, bytes(bad), keys), "changed configuration"
        j = fit.find((t / "k.bin").read_bytes()[:64]); bad = bytearray(fit); bad[j + 9] ^= 1
        assert "does not match its sha256 hash" in dies(c.fit_check, bytes(bad), keys), "changed kernel"
        _, other = make("other")
        assert "not signed by U-Boot's required key 'other'" in dies(c.fit_check, fit, other)
        j = fit.find(b"sha256,rsa2048"); bad = fit[:j] + b"sha256,rsa4096" + fit[j + 14:]
        assert "not signed by" in dies(c.fit_check, bad, keys), "U-Boot takes only its key's algo"
        hdr = struct.unpack(">10I", fit[:40])  # libfdt's header checks
        for i, v in ((5, 1), (6, 18), (5, hdr[6] - 1), (4, hdr[1] + 1), (8, len(fit)), (9, hdr[1]), (2, hdr[1] + 4), (3, 36), (9, hdr[9] + 4), (8, hdr[8] - 1)):
            bad = struct.pack(">10I", *hdr[:i], v, *hdr[i + 1:]) + fit[40:]
            assert "not a FIT" in dies(c.fit_check, bad, keys), (i, v)
        # a signature over the kernel only: the configuration's fdt image could be swapped
        (t / "cov.its").write_text('/dts-v1/; / { description = "t"; #address-cells = <1>;\n images {\n'
            ' kernel { data = /incbin/("k.bin"); type = "kernel"; arch = "arm64"; os = "linux"; compression = "none";\n'
            '  load = <0x80000>; entry = <0x80000>; hash-1 { algo = "sha256"; }; };\n'
            ' fdt-1 { data = /incbin/("e.dts"); type = "flat_dt"; arch = "arm64"; compression = "none"; hash-1 { algo = "sha256"; }; }; };\n'
            ' configurations { default = "conf"; conf { kernel = "kernel"; fdt = "fdt-1";\n'
            '  signature-1 { algo = "sha256,rsa2048"; key-name-hint = "prod"; sign-images = "kernel"; }; }; }; };\n')
        sh("dtc", "-O", "dtb", "-o", "cov.dtb", "e.dts")
        sh("mkimage", "-f", "cov.its", "-k", "keys", "-K", "cov.dtb", "-r", "cov.itb")
        assert dies(c.fit_check, (t / "cov.itb").read_bytes(), c.required_keys((t / "cov.dtb").read_bytes())) == \
            "pib: the kernel FIT signature does not cover /images/fdt-1, /images/fdt-1/hash-1"
        assert "not a FIT" in dies(c.fit_check, b"junk" * 20, keys)
        def fdt(conf, hashes):   # unsigned: no keys, so only the configuration and image hashes are checked
            (t / "x.dts").write_text('/dts-v1/; / { images { kernel { data = [00]; %s }; };\n'
                                     ' configurations { default = "conf"; conf { %s }; }; };\n' % (hashes, conf))
            sh("dtc", "-O", "dtb", "-o", "x.dtb", "x.dts"); return (t / "x.dtb").read_bytes()
        H0 = 'hash-1 { algo = "sha256"; value = [%s]; };' % c.hashlib.sha256(b"\0").hexdigest()
        c.fit_check(fdt('kernel = "kernel";', H0), {})
        assert "has no kernel" in dies(c.fit_check, fdt('fdt = "kernel";', H0), {})
        assert "has no kernel" in dies(c.fit_check, fdt('kernel = "gone";', H0), {})
        CRC = 'hash-1 { algo = "crc32"; value = <0xd202ef8d>; };'  # crc32 of the one byte 00
        MD5 = 'hash-1 { algo = "md5"; value = [%s]; };' % c.hashlib.md5(b"\0").hexdigest()
        for bad in ("", CRC, MD5, MD5.replace("md5", "sha1").replace(c.hashlib.md5(b"\0").hexdigest(), c.hashlib.sha1(b"\0").hexdigest()),
                    H0.replace("value", "uboot-ignore = <1>; value")):  # only sha256 guards an image; the board skips an ignored one
            assert "has no hash that can be checked" in dies(c.fit_check, fdt('kernel = "kernel";', bad), {}), bad
        c.fit_check(fdt('kernel = "kernel";', CRC + H0.replace("hash-1", "hash-2")), {})
        c.fit_check(fdt('kernel = "kernel";', 'hash-2 { algo = "crc16-ccitt"; value = [00 00]; };' + H0), {})
        c.fit_check(fdt('kernel = "kernel";', 'hash-2 { algo = "md5"; value = [00]; uboot-ignore = <1>; };' + H0), {})
        c.fit_check(fdt('kernel = "kernel";', MD5.replace("hash-1", "hash-2") + H0), {})
        assert "does not match its sha256 hash" in dies(c.fit_check, fdt('kernel = "kernel";', H0.replace("[6e", "[6f")), {})
        # U-Boot checks every hash node: one it cannot compute, or a wrong crc, fails the image
        for bad in ('hash-2 { algo = "sha256"; };', 'hash-2 { value = [00]; };', 'hash-2 { algo = "sha3_256"; value = [00]; };',
                    'hash-2 { algo = "shake_128"; value = [00]; };', 'hash-2 { algo = "sha256,x"; value = [00]; };',
                    'hash-2 { algo = "sha384"; value = [00]; };', 'hash-2 { algo = "sha512"; value = [00]; };',  # not in the board's U-Boot
                    'hash-2 { algo = "sha256"; hash-ignore = <1>; };'):
            assert "is a hash U-Boot cannot check" in dies(c.fit_check, fdt('kernel = "kernel";', H0 + bad), {}), bad
        assert "does not match its crc32 hash" in dies(c.fit_check, fdt('kernel = "kernel";', H0 + CRC.replace("hash-1", "hash-2").replace("8d>", "8e>")), {})
        # external data as U-Boot finds it: data-position, then data-offset, then data; each one 32-bit cell
        D0 = H0.replace(c.hashlib.sha256(b"\0").hexdigest(), c.hashlib.sha256(b"\xd0").hexdigest())
        for ext in ("data-position = <0>;", "data-offset = <0x7fffffff>; data-position = <0>;"):
            c.fit_check(fdt('kernel = "kernel";', ext + "data-size = <1>;" + D0), {})  # the first byte of the file
        for ext, why in (("data-position = <0>;", "data-size is not one"), ("data-position = <0>; data-size = <0 1>;", "data-size is not one"),
                         ("data-position = <0>; data-size = [00 01];", "data-size is not one"),
                         ("data-position = <0 0>; data-size = <1>;", "data-position is not one"),
                         ("data-offset = [00]; data-size = <1>;", "data-offset is not one")):
            assert why in dies(c.fit_check, fdt('kernel = "kernel";', ext + D0), {}), ext
        assert "/images/kernel: it has no data" in dies(c.fit_check, fdt('kernel = "kernel";', H0).replace(b"data\0", b"dat_\0"), {})
        assert c.required_keys(b"no trees here") == {}
        # trees U-Boot refuses or reads otherwise: a duplicate property (libfdt takes the first), a sibling
        # libfdt could find in a node's place, anything before or after the root node, external data past the end
        def forced(dts):
            (t / "y.dts").write_text(dts)
            subprocess.run(["dtc", "-f", "-O", "dtb", "-o", "y.dtb", "y.dts"], cwd=t, capture_output=True)
            return (t / "y.dtb").read_bytes()
        X = 'configurations { default = "conf"; conf { kernel = "kernel"; }; }; };'
        K = 'kernel { data = [00]; %s }; ' % H0
        assert "does not match its sha256" in dies(c.fit_check, forced('/dts-v1/; / { images { kernel { data = [01]; data = [00]; %s }; }; ' % H0 + X), {})
        c.fit_check(forced('/dts-v1/; / { images { kernel { data = [00]; data = [01]; %s }; }; ' % H0 + X), {})
        for name, dts in (("kernel@0 before kernel", '/dts-v1/; / { images { kernel@0 { data = [01]; }; %s}; ' % K + X),
                          ("kernel after kernel@1", '/dts-v1/; / { images { %skernel@1 { data = [01]; }; }; ' % K + X),
                          ("conf@1 before conf", '/dts-v1/; / { images { %s}; configurations { default = "conf"; '
                           'conf@1 { kernel = "kernel"; }; conf { kernel = "kernel"; }; }; };' % K)):
            assert "not a FIT" in dies(c.fit_check, forced(dts), {}), name
        c.fit_check(forced('/dts-v1/; / { images { %skernel-2 { data = [01]; }; }; ' % K + X), {})  # kernel-2 is no clash
        for at in ("images { %sfoo@1 { }; };" % K, "images { kernel { data = [00]; %s x@1 { }; }; };" % H0):
            assert "with '@'" in dies(c.fit_check, forced('/dts-v1/; / { %s ' % at + X), {}), at  # fdt_check_no_at
        for n, ok_ in ((190, True), (191, False)):  # /images/<name>: len("/images") + 2 + n < 200
            f = forced('/dts-v1/; / { images { %s %s { }; }; ' % (K, "n" * n) + X)
            if ok_:
                c.fit_check(f, {})
            else:
                assert "path too long" in dies(c.fit_check, f, {})
        def raw(*tok):
            """A device tree from ("{", name), ("}",), (name, value), ("nop",) in order, as dtc cannot write it."""
            sb, st = b"", b""
            for t_ in tok:
                if t_[0] == "{":
                    n = t_[1].encode() + b"\0"; sb += struct.pack(">I", 1) + n + bytes(-len(n) % 4)
                elif t_[0] in ("}", "nop"):
                    sb += struct.pack(">I", 2 if t_[0] == "}" else 4)
                else:
                    st += t_[0].encode() + b"\0"
                    sb += struct.pack(">3I", 3, len(t_[1]), len(st) - len(t_[0]) - 1) + t_[1] + bytes(-len(t_[1]) % 4)
            sb += struct.pack(">I", 9)
            return struct.pack(">10I", 0xd00dfeed, 56 + len(sb) + len(st), 56, 56 + len(sb), 40, 17, 16, 0, len(st), len(sb)) \
                + bytes(16) + sb + st
        HV = c.hashlib.sha256(b"\0").digest()
        def fitr(kernel=(("data", b"\0"),), root="", after=()):
            return raw(("{", root), ("{", "images"), ("{", "kernel"), *kernel, ("{", "hash-1"), ("algo", b"sha256\0"),
                       ("value", HV), ("}",), ("}",), ("}",), ("{", "configurations"), ("{", "conf"),
                       ("kernel", b"kernel\0"), ("}",), ("}",), ("}",), *after)
        c.fit_check(fitr(), {})  # the builder itself
        assert "property data after a subnode" in dies(c.fit_check, raw(
            ("{", ""), ("{", "images"), ("{", "kernel"), ("{", "hash-1"), ("algo", b"sha256\0"), ("value", HV), ("}",),
            ("data", b"\0"), ("}",), ("}",), ("{", "configurations"), ("{", "conf"), ("kernel", b"kernel\0"), ("}",), ("}",), ("}",)), {})
        assert "the root node has a name" in dies(c.fit_check, fitr(root="x"), {})
        assert "has a '/'" in dies(c.fit_check, raw(("{", ""), ("{", "a/b"), ("}",), ("}",)), {})
        deep = lambda n: fitr(kernel=(("data", b"\0"),) + (("{", "a"),) * n + (("}",),) * n)  # noqa: E731
        c.fit_check(deep(29), {})  # /images/kernel/a/...: 31 levels below the root
        assert "deeper than U-Boot reads" in dies(c.fit_check, deep(30), {})  # 32: fdt_find_regions' FDT_MAX_DEPTH
        f = fitr(); h = list(struct.unpack(">10I", f[:40]))
        for rsv in (h[1] - 8, h[1]):  # the header is not signed: a map with no zero-size entry before the end
            assert "memory reservation map" in dies(c.fit_check, struct.pack(">10I", *h[:4], rsv, *h[5:]) + f[40:], {}), rsv
        for after in ((("nop",),), (("{", ""), ("}",))):  # as fdt_check_full: nothing between the root and FDT_END
            assert "goes on after its root node" in dies(c.fit_check, fitr(after=after), {}), after
        # the boards boot #conf, whatever the default names
        assert "no configuration 'conf'" in dies(c.fit_check, forced('/dts-v1/; / { images { %s}; configurations { default = "conf-1"; '
                                                                       'conf-1 { kernel = "kernel"; }; }; };' % K), {})
        assert "configuration 'conf' has no kernel" in dies(c.fit_check, forced('/dts-v1/; / { images { %s}; configurations { default = "conf"; '
                                                                                'conf-2 { kernel = "kernel"; }; conf { }; }; };' % K), {})
        ok = fdt('kernel = "kernel";', H0); h = struct.unpack(">10I", ok[:40])
        nop = struct.pack(">10I", h[0], h[1] + 4, h[2], h[3] + 4, *h[4:9], h[9] + 4) + ok[40:h[2]] + b"\0\0\0\4" + ok[h[2]:]
        assert "not a FIT" in dies(c.fit_check, nop, {}), "FDT_NOP before the root"
        c.fit_check(nop[:h[2]] + ok[h[2]:h[2] + 8] + b"\0\0\0\4" + nop[h[2] + 12:], {})  # a NOP inside the root is fine
        for size in (1, 0x10000):
            past = forced('/dts-v1/; / { images { kernel { data-position = <0>; data-size = <%d>; %s }; }; ' % (
                size, H0.replace(c.hashlib.sha256(b"\0").hexdigest(), c.hashlib.sha256(b"\xd0").hexdigest())) + X)
            if size == 1:
                c.fit_check(past, {})  # the first byte of the file, 0xd0
            else:
                assert "runs past the end of the file" in dies(c.fit_check, past, {})
        # signature nodes U-Boot reads more strictly, edited in place: the strings block keeps its order
        def setprop(f, node, name, value):
            """f with node's property name set to value (added first in the node when absent)."""
            h = list(struct.unpack(">10I", f[:40])); tags, path, at = c.fdt_parse(f)[1], [], None
            for tag, off, nxt, nm in tags:
                path = path + [nm] if tag == 1 else path[:-1] if tag == 2 else path
                if tag == 1 and nm == node:
                    at = end = nxt
                if tag == 3 and path[-1] == node and nm == name:
                    at, end = off, nxt
            st = f[h[3]:h[3] + h[8]]
            if b"\0" + name.encode() + b"\0" not in b"\0" + st:
                st += name.encode() + b"\0"
            prop = struct.pack(">3I", 3, len(value), (b"\0" + st).index(b"\0" + name.encode() + b"\0")) + value
            sb = f[h[2]:h[2] + h[9]]; sb = sb[:at] + prop + bytes(-len(prop) % 4) + sb[end:]
            h[9], h[3], h[8] = len(sb), h[2] + len(sb), len(st); h[1] = h[3] + h[8]
            return struct.pack(">10I", *h) + f[40:h[2]] + sb + st
        sig = "/configurations/conf/signature-1"; sp = c.fdt_parse(fit)[0][sig]
        c.fit_check(setprop(fit, sig, "value", sp["value"]), keys)  # the editor itself changes nothing that counts
        c.fit_check(setprop(fit, sig, "padding", b"pkcs-1.5\0"), keys)
        for name, prop, value in (("empty padding", "padding", b"\0"), ("no padding string", "padding", b""),
                                  ("pss padding", "padding", b"pss\0"), ("257-byte value", "value", b"\0" + sp["value"]),
                                  ("hashed-nodes without its last NUL", "hashed-nodes", sp["hashed-nodes"][:-1])):
            assert "not signed by" in dies(c.fit_check, setprop(fit, sig, prop, value), keys), name
        more = lambda k: setprop(fit, sig, "hashed-nodes", sp["hashed-nodes"] + b"/x\0" * k)  # noqa: E731  names no node
        n = sp["hashed-nodes"].count(b"\0")
        c.fit_check(more(100 - n), keys)                    # U-Boot's limit is 100 hashed nodes
        assert "not signed by" in dies(c.fit_check, more(101 - n), keys)
        assert "not signed by" in dies(c.fit_check, setprop(fit, sig, "hashed-strings", sp["hashed-strings"] + bytes(4)), keys)
        # a kernel with its own signature node (FIT_SIGN_INDIVIDUAL) is not a hash the configuration must cover
        (t / "ind.its").write_text(re.sub(r'key-name-hint = "\w+"', 'key-name-hint = "prod"', (t / "t.its").read_text()).replace(
            'hash-1 { algo = "sha256"; }; }; };', 'hash-1 { algo = "sha256"; }; signature-1 { algo = "sha256,rsa2048"; '
            'key-name-hint = "prod"; }; }; };'))
        sh("mkimage", "-f", "ind.its", "-k", "keys", "-r", "ind.itb")
        c.fit_check((t / "ind.itb").read_bytes(), keys)
        # the keys U-Boot requires, read as libfdt does: /signature's direct children, required as a C string
        src = subprocess.run(["dtc", "-I", "dtb", "-O", "dts", "prod.dtb"], cwd=t, capture_output=True, text=True).stdout
        def ctl(edit):
            return forced(edit(src))
        assert 'required = "conf";' in src and "key-prod {" in src
        assert c.required_keys(ctl(lambda d: d.replace('required = "conf";', 'required = "conf", "x";'))) == keys
        assert c.required_keys(ctl(lambda d: d.replace("signature {", "signature@0 {"))) == keys
        for name, edit, node in (("nested key", lambda d: d.replace("key-prod {", "x { key-prod {").replace("};\n\t};\n};", "}; };\n\t};\n};"),
                                  "/signature/x/key-prod"),
                                 ("not conf, with an images node", lambda d: d.replace('"conf"', '"conX"').replace(
                                     "signature {", "images { };\n\tsignature {"), "/images")):
            d = ctl(edit)
            assert node in c.fdt_parse(d)[0], name
            assert "requires no FIT key" in dies(c.required_keys, b"junk" + d), name
        # a tree pib cannot read is not passed over: libfdt would not see a property after a subnode
        d = (t / "prod.dtb").read_bytes(); big = d[:4] + (len(d) + 4).to_bytes(4, "big") + d[8:]
        assert "pib cannot read (the tree runs past the end of the file)" in dies(c.required_keys, b"junk" + big)
        assert "pib cannot read (property model after a subnode)" in dies(
            c.required_keys, raw(("{", ""), ("{", "a"), ("}",), ("model", b"m\0"), ("}",)))
        # every control DTB must require a key; the multi-DTB container (a FIT) holds none
        nokey = forced('/dts-v1/; / { model = "bare"; };')
        assert "device tree 'bare' requires no FIT key" in dies(c.required_keys, b"junk" + (t / "prod.dtb").read_bytes() + nokey)
        (t / "box.dts").write_text('/dts-v1/; / { images { fdt-1 { data = /incbin/("prod.dtb"); }; }; '
                                   'configurations { default = "conf"; conf { fdt = "fdt-1"; }; }; };')
        sh("dtc", "-O", "dtb", "-o", "box.dtb", "box.dts")
        assert c.required_keys((t / "box.dtb").read_bytes()) == keys, "the multi-DTB container: a FIT of device trees"
        assert "requires no FIT key" in dies(c.required_keys, ok), "a FIT of other images is no container"
        # check_secure_boot: no key, the development key without --dev, and with it
        devfit, _ = make("dev")
        boot = t / "root/boot"; boot.mkdir(parents=True)
        (boot / "fitImage").write_bytes(devfit); (boot / "fip.bin").write_bytes(b"x")
        (boot / "u-boot.bin").write_bytes(b"x")
        assert "no required FIT key" in dies(c.check_secure_boot, t / "root", False)
        dtb = (t / "dev.dtb").read_bytes(); h = list(struct.unpack(">10I", dtb[:40]))
        st, sz = dtb[h[2]:h[2] + h[9]], dtb[h[3]:h[3] + h[8]]  # libfdt takes the blocks in any order
        moved = struct.pack(">10I", *h[:2], h[2] + len(sz), h[2], *h[4:]) + dtb[40:h[2]] + sz + st + dtb[h[3] + h[8]:]
        v16 = struct.pack(">10I", *h[:5], 16, 16, *h[7:9], 0xffffffff) + dtb[40:]  # struct size unused
        for b in (dtb, moved, v16):
            (boot / "u-boot.bin").write_bytes(b"pad" + b)
            assert "need --dev" in dies(c.check_secure_boot, t / "root", False)
        c.check_secure_boot(t / "root", True)
        (boot / "fitImage").write_bytes(fit)                    # signed by prod, U-Boot wants dev
        assert "not signed by" in dies(c.check_secure_boot, t / "root", True)
else:
    FIT_SKIPPED = True
# fip_entry / check_fip_uboot: the U-Boot inside fip.bin must be /boot/u-boot.bin
def fip(*entries, magic=0xAA640001, end=True):
    toc = [(u, d) for u, d in entries] + ([(bytes(16), b"")] if end else [])
    pos, head, body = 16 + 40 * len(toc), struct.pack("<IIQ", magic, 1, 0), b""
    for u, d in toc:
        head += struct.pack("<16sQQQ", u, pos + len(body) if d else 0, len(d), 0); body += d
    return head + body
OTHER, UB = bytes(range(1, 17)), b"u-boot" * 100
bl33 = lambda b: c.fip_entry(b, c.BL33_UUID)  # noqa: E731
assert c.fip_entry(fip((OTHER, b"bl31"), (c.BL33_UUID, UB)), OTHER) == b"bl31", "any UUID"
assert c.fip_entry(fip((OTHER, b"bl31")), c.TBBR["trusted_key_cert"]) is None, "absent UUID"
assert bl33(fip((OTHER, b"bl31"), (c.BL33_UUID, UB), (OTHER, b"cert"))) == UB, "middle entry"
assert bl33(fip((c.BL33_UUID, UB))) == UB, "only entry"
assert bl33(fip((c.BL33_UUID, b""))) == b"", "empty U-Boot entry"
assert bl33(fip((OTHER, b"bl31"))) is None, "no U-Boot entry"
assert bl33(fip((OTHER, b"x"), (c.BL33_UUID, UB), end=False)) == UB, "no end marker"
assert bl33(fip((OTHER, b"x"), end=False)) is None, "no end marker, no U-Boot"
assert bl33(fip((c.BL33_UUID, UB), magic=0xAA640002)) is None, "wrong magic"
assert bl33(fip((c.BL33_UUID, UB))[:4] + bytes(4) + fip((c.BL33_UUID, UB))[8:]) is None, "serial number 0, as TF-A"
assert bl33(fip() + struct.pack("<16sQQQ", c.BL33_UUID, 0, 4, 0)) is None, "entry after the end"
assert all(bl33(b) is None for b in (b"", b"x", fip((c.BL33_UUID, UB))[:55])), "too short"
for cut in (fip((c.BL33_UUID, UB))[:-1], fip((OTHER, b"x" * 9), (c.BL33_UUID, UB))[:-1]):
    assert "fip.bin: a FIP entry runs past the end of the file" in dies(bl33, cut)
assert c.fip_entry(fip((c.BL33_UUID, UB))[:-1], OTHER) is None, "only the entry asked for is checked"
assert bl33(fip((c.BL33_UUID, b""), end=False)) == b"", "table ends at end of file"
assert bl33(fip((c.BL33_UUID, b"first"), (c.BL33_UUID, b"second"))) == b"first", "first entry wins"
assert c.BL33_UUID == bytes.fromhex("d6d0eea7fcead54b97829934f234b6e4"), "TF-A's BL33 UUID"
with tempfile.TemporaryDirectory() as t:
    boot = Path(t) / "boot"; boot.mkdir()
    (boot / "fip.bin").write_bytes(fip((OTHER, b"bl31"), (c.BL33_UUID, UB)))
    (boot / "u-boot.bin").write_bytes(UB)
    c.check_fip_uboot(t)
    for other in (UB[:-1], UB + b"x", UB.replace(b"u", b"v", 1), b""):
        (boot / "u-boot.bin").write_bytes(other)
        assert "not the U-Boot inside /boot/fip.bin" in dies(c.check_fip_uboot, t), other[:8]
    (boot / "u-boot.bin").write_bytes(UB)
    for bad in (b"junk" * 20, fip((OTHER, UB))):
        (boot / "fip.bin").write_bytes(bad)
        assert "not the U-Boot inside /boot/fip.bin" in dies(c.check_fip_uboot, t)
    for u in (UB, UB[:-1]):  # a cut fip.bin, whatever u-boot.bin holds
        (boot / "fip.bin").write_bytes(fip((c.BL33_UUID, UB))[:-1]); (boot / "u-boot.bin").write_bytes(u)
        assert "fip.bin: a FIP entry runs past the end of the file" in dies(c.check_fip_uboot, t), len(u)
    # the check runs in cmd_finish, after the boot files are known to exist
    (boot / "fip.bin").write_bytes(fip((c.BL33_UUID, UB))); (boot / "fitImage").write_bytes(b"f")
    (Path(t) / "lib/linux-image-6-m").mkdir(parents=True)
    (Path(t) / "etc").mkdir(); (Path(t) / "var/lib/dpkg").mkdir(parents=True); (Path(t) / "var/lib/apt/lists").mkdir(parents=True)
    (Path(t) / "var/lib/dpkg/status").write_text("".join(
        f"Package: {p}\nStatus: install ok installed\nVersion: 1\n\n"
        for p in ("linux-image-6-m", "u-boot-m", "atf-m", "troot-m")))
    (Path(t) / "var/lib/apt/lists/repo.sima.ai_dists_x_Packages").write_text(
        "".join(f"Package: {p}\nVersion: 1\n\n" for p in ("linux-image-6-m", "u-boot-m", "atf-m", "troot-m")))
    (Path(t) / "policy.json").write_text(json.dumps(
        {"own_sources": False, "base": "minimal", "dev": False, "target": "m", "vendor": "Acme"}))
    fin = argparse.Namespace(root=t, build=t)
    assert "not the U-Boot inside /boot/fip.bin" in dies(c.cmd_finish, fin), "cmd_finish refuses"
    (boot / "u-boot.bin").write_bytes(UB)
    c.cmd_finish(fin)
    assert [p["name"] for p in json.loads((Path(t) / "packages.json").read_text())] == \
        ["atf-m", "linux-image-6-m", "troot-m", "u-boot-m"], "cmd_finish passes with the matching U-Boot"
    assert (Path(t) / "etc/buildinfo").read_text() == "VENDOR = Acme\n", "vendor from policy.json"
    # cmd_finish refusals: empty boot file, two kernel sets, ATF from another repo, a missing boot package
    (boot / "fitImage").write_bytes(b"")
    assert "lacks /boot/fitImage" in dies(c.cmd_finish, fin); (boot / "fitImage").write_bytes(b"f")
    (Path(t) / "lib/linux-image-7-m").mkdir()
    assert "would mix kernel/DTB sets: linux-image-6-m, linux-image-7-m" in dies(c.cmd_finish, fin)
    (Path(t) / "lib/linux-image-7-m").rmdir()
    lists = Path(t) / "var/lib/apt/lists"
    (lists / "repo.sima.ai_dists_x_Packages").rename(lists / "deb.debian.org_dists_x_Packages")
    assert "the tRoot package cannot come from debian" in dies(c.cmd_finish, fin)
    sima = (lists / "deb.debian.org_dists_x_Packages").read_text(); (lists / "deb.debian.org_dists_x_Packages").unlink()
    for local, msg in (("troot-m", "the tRoot package cannot come from customer"), ("atf-m", None)):
        (lists / "repo.sima.ai_dists_x_Packages").write_text(sima.replace(f"Package: {local}\n", "Package: x\n"))
        (lists / "localhost_dists_x_Packages").write_text(f"Package: {local}\nVersion: 1\n\n")
        if msg:
            assert msg in dies(c.cmd_finish, fin)
        else:
            c.cmd_finish(fin)                           # the customer's ATF (custom-debs/)
    (lists / "localhost_dists_x_Packages").unlink(); (lists / "repo.sima.ai_dists_x_Packages").write_text(sima)
    st = Path(t) / "var/lib/dpkg/status"; full = st.read_text()
    st.write_text(full.replace("Package: atf-m", "Package: atf-other"))
    assert "must hold one ATF package, found 0: none" in dies(c.cmd_finish, fin)
    st.write_text(full); c.cmd_finish(fin)
    pol = Path(t) / "policy.json"; minimal = pol.read_text()
    pol.write_text(minimal.replace('"minimal"', '"securepalette"'))
    real = os.uname
    try:  # re-keying needs x86-64 (aictool): reach the tRoot check on an aarch64 runner too
        os.uname = lambda: argparse.Namespace(machine="x86_64")
        assert "put a signed troot-m-pib" in dies(c.cmd_finish, fin), "securepalette re-keys the tRoot"
    finally:
        os.uname = real
    pol.write_text(minimal.replace('"minimal"', '"securepalette"').replace('"dev": false', '"dev": true'))
    assert "no /boot/secure/rotpk.hash" in dies(c.cmd_finish, fin), "--dev keeps SiMa's tRoot; checks the ROT key"
    pol.write_text(minimal)
# check_fip_chain / check_rotpk: fip.bin as BL1 and BL2 check it, on a FIP laid out as TF-A's
# cert_create and fiptool lay it out (each certificate signed with the key it carries)
with tempfile.TemporaryDirectory() as t:
    t = Path(t); boot = t / "boot"; (boot / "secure").mkdir(parents=True)
    sh = lambda *a: subprocess.run(a, cwd=t, check=True, capture_output=True).stdout  # noqa: E731
    def tlv(tag, body):
        n = len(body)
        return bytes([tag]) + (bytes([n]) if n < 128 else bytes([0x80 | 2]) + n.to_bytes(2, "big")) + body
    def key(name, curve="prime256v1"):
        sh("openssl", "ecparam", "-name", curve, "-genkey", "-noout", "-out", f"{name}.pem")
        return sh("openssl", "pkey", "-in", f"{name}.pem", "-pubout", "-outform", "DER")
    def digest(data):  # DigestInfo, sha256
        return tlv(0x30, tlv(0x30, tlv(6, bytes.fromhex("608648016503040201"))) + tlv(4, hashlib.sha256(data).digest()))
    def cert(name, signer, exts, carried=None):
        """A certificate carrying carried's key (signer's by default), signed with signer's key."""
        args = [a for arc, v in exts.items() for a in ("-addext", f"1.3.6.1.4.1.4128.2100.{arc}=critical,DER:{v.hex()}")]
        if carried is None:
            sh("openssl", "req", "-new", "-x509", "-key", f"{signer}.pem", "-subj", f"/CN={name}", "-days", "1",
               *args, "-outform", "DER", "-out", f"{name}.der")
        else:
            sh("openssl", "req", "-new", "-x509", "-key", f"{signer}.pem", "-subj", "/CN=ca", "-days", "1", "-out", "ca.crt")
            sh("openssl", "req", "-new", "-key", f"{carried}.pem", "-subj", f"/CN={name}", *args, "-out", "x.csr")
            sh("openssl", "x509", "-req", "-in", "x.csr", "-CA", "ca.crt", "-CAkey", f"{signer}.pem", "-days", "1",
               "-copy_extensions", "copyall", "-outform", "DER", "-out", f"{name}.der")
        return (t / f"{name}.der").read_bytes()
    U = {n: c.TBBR_HASHES[a][1] for a, n in ((201, "bl2"), (603, "bl31"), (1001, "bl32"), (1002, "x1"), (1003, "x2"),
                                               (1201, "bl33"))}
    U["tbcfg"] = bytes.fromhex("6c0458ffaf6b7d4f82edaa27bc69bfd2")  # TB_FW_CONFIG: modalix's BL2 never loads it
    K = {n: key(n) for n in ("tw", "ntw", "soc", "tos", "nt", "other")}
    K["rot"] = key("rot", "secp384r1")
    anchor = hashlib.sha256(K["rot"]).hexdigest()
    IMG = {"bl2": b"bl2", "bl31": b"bl31", "bl32": b"hdr", "x1": b"pager", "bl33": UB}
    def make(img=IMG, drop=(), **swap):
        """fip.bin holding img, with certificates that sign IMG; swap replaces a certificate by name.
        TB_FW_CONFIG is optional and not given (an all-zero hash), BL32_EXTRA2 is empty (left out)."""
        signed = IMG if img is IMG or img.get("x1") != b"" else img
        certs = {
            "trusted_key_cert": cert("tk", "rot", {302: K["tw"], 303: K["ntw"]}),
            "tb_fw_cert": cert("tb", "rot", {201: digest(signed["bl2"]), 202: tlv(0x30, tlv(0x30, tlv(6, bytes.fromhex(
                "608648016503040201"))) + tlv(4, bytes(32)))}),
            "soc_fw_key_cert": cert("sk", "tw", {501: K["soc"]}), "soc_fw_content_cert": cert("sc", "soc", {603: digest(signed["bl31"])}),
            "tos_fw_key_cert": cert("ok", "tw", {901: K["tos"]}),
            "tos_fw_content_cert": cert("oc", "tos", {1001: digest(signed["bl32"]), 1002: digest(signed["x1"]), 1003: digest(b"")}),
            "nt_fw_key_cert": cert("nk", "ntw", {1101: K["nt"]}), "nt_fw_content_cert": cert("nc", "nt", {1201: digest(signed["bl33"])})}
        certs.update(swap)
        return fip(*[(U[n], d) for n, d in img.items() if d and n not in drop], *[(c.TBBR[n], d) for n, d in certs.items()])
    good = make()
    TB = c.fip_entry(good, c.TBBR["tb_fw_cert"])  # tb_fw_cert, and where its outer fields start
    _, (alg, _), (sig, sig_body) = c.der(c.der(TB)[0][1])
    ALG, SIG = len(TB) - len(alg) - len(sig), len(TB) - len(sig)  # the outer algorithm's and signature's tags
    BITS = SIG + len(sig) - len(sig_body)  # the signature's unused-bits byte
    c.check_fip_chain(good, anchor)
    c.check_fip_chain(make(dict(IMG, x1=b"")), anchor)  # an empty image is left out of the FIP
    anchor_file = boot / "secure/rotpk.hash"
    (boot / "fip.bin").write_bytes(good)
    assert "no /boot/secure/rotpk.hash" in dies(c.check_rotpk, t)
    anchor_file.write_text(anchor + "\n"); c.check_rotpk(t)
    anchor_file.write_text(anchor.upper()); c.check_rotpk(t)
    for bad in (hashlib.sha256(K["other"]).hexdigest(), "", anchor[:-1]):
        anchor_file.write_text(bad + "\n")
        assert "signed with a ROT key other than" in dies(c.check_rotpk, t), bad[:8]
    flip = lambda b: b[:-1] + bytes([b[-1] ^ 1])  # noqa: E731
    def first(f, uuid, pos, size):
        """f with a ToC entry for uuid put first (pos, size as given), the other entries' data unmoved."""
        end = next(i for i in range(16, len(f), 40) if f[i:i + 16] == bytes(16))
        moved = [struct.unpack_from("<16sQQQ", f, i) for i in range(16, end, 40)]
        return f[:16] + struct.pack("<16sQQQ", uuid, pos, size, 0) + b"".join(
            struct.pack("<16sQQQ", u, q + 40 if n else q, n, fl) for u, q, n, fl in moved) + f[end:]
    assert c.fip_entry(first(good, OTHER, 0, 4), OTHER) == good[:4]
    c.check_fip_chain(first(good, OTHER, 0, 4), anchor)  # entries move, data stays: still verifies
    for pos, size in ((len(good) + 40, 1), (16, 0), (56, 100)):  # an image TF-A never loads is not checked
        c.check_fip_chain(first(good, U["tbcfg"], pos, size), anchor)
    assert "has no trusted_key_cert" in dies(c.check_fip_chain, good[:4] + bytes(4) + good[8:], anchor), "serial number 0"
    for name, bad, want in (
            # carries the ROT key but is signed by another (what the old SPKI-only check accepted)
            ("rot key, other signer", make(trusted_key_cert=cert("tk2", "other", {302: K["tw"], 303: K["ntw"]}, carried="rot")),
             "signature of trusted_key_cert does not verify"),
            ("BL2 cert on another key", make(tb_fw_cert=cert("tb2", "other", {201: digest(b"bl2")})), "ROT key other than"),
            ("BL33 bit flipped", make(dict(IMG, bl33=flip(UB))), "bl33 does not match the hash nt_fw_content_cert signs"),
            ("OP-TEE pager flipped", make(dict(IMG, x1=b"pagex")), "bl32_extra1 does not match"),
            ("BL31 swapped", make(dict(IMG, bl31=b"evil")), "bl31 does not match"),
            ("NT content key not named", make(nt_fw_content_cert=cert("nc2", "other", {1201: digest(UB)})),
             "nt_fw_content_cert is not signed with the key its key certificate names"),
            ("NT key cert under the trusted world key", make(nt_fw_key_cert=cert("nk2", "tw", {1101: K["nt"]})),
             "nt_fw_key_cert is not signed with the key the trusted key certificate names"),
            ("no BL33", make(drop=("bl33",)), "has no bl33 that nt_fw_content_cert signs"),
            ("no BL33 hash", make(nt_fw_content_cert=cert("nc3", "nt", {})), "has no bl33 that nt_fw_content_cert signs"),
            ("signed pager missing", make(drop=("x1",)), "bl32_extra1 does not match"),
            ("no SoC key cert", fip(*[(u, d) for u, d in ((c.TBBR["trusted_key_cert"], c.fip_entry(good, c.TBBR["trusted_key_cert"])),
                                                         (c.TBBR["tb_fw_cert"], c.fip_entry(good, c.TBBR["tb_fw_cert"])))]),
             "has no soc_fw_key_cert"),
            ("cut certificate", make(trusted_key_cert=cert("tk", "rot", {302: K["tw"], 303: K["ntw"]})[:-10]), "malformed certificate"),
            ("junk certificate", make(tb_fw_cert=b"\x30\x03junk"), "malformed certificate"),
            ("not a fip", b"not a fip", "has no trusted_key_cert"),
            # bytes outside the signed part that TF-A's cert_parse refuses
            ("trailing bytes", make(tb_fw_cert=TB + b"\x05\x00"), "malformed certificate"),
            ("outer tag", make(tb_fw_cert=b"\x31" + TB[1:]), "not a certificate TF-A's cert_create makes"),
            ("unused signature bits", make(tb_fw_cert=TB[:BITS] + b"\x07" + TB[BITS + 1:]), "not a certificate"),
            ("signature not a BIT STRING", make(tb_fw_cert=TB[:SIG] + b"\x04" + TB[SIG + 1:]), "not a certificate"),
            ("bytes after the ECDSA signature", make(tb_fw_cert=tlv(0x30, TB[len(TB) - len(c.der(TB)[0][1]):SIG] +
                                                                     tlv(3, sig_body + b"\x05\x00"))), "not a certificate"),
            ("signature of three INTEGERs", make(tb_fw_cert=tlv(0x30, TB[len(TB) - len(c.der(TB)[0][1]):SIG] + tlv(3, b"\0" + tlv(
                0x30, c.der(sig_body[1:])[0][1] + b"\x02\x01\x01")))), "not a certificate"),
            ("outer algorithm differs", make(tb_fw_cert=TB[:ALG] + b"\x31" + TB[ALG + 1:]), "not a certificate"),
            # an optional image whose ToC entry points past the file is not absent
            ("BL32_EXTRA2 outside the file", first(good, U["x2"], 0, len(good) + 41), "fip.bin: a FIP entry runs past the end")):
        assert want in dies(c.check_fip_chain, bad, anchor), name
# gen_leaf: a failed certificate swap restores the old key; a good renew changes both
with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    c.gen_keys(t, "ecdsa-p384", "T")
    k0, c0 = (t / "swu-signing.key").read_bytes(), (t / "swu-signing.crt").read_bytes()
    real = os.replace
    for exc in (OSError("disk full"), KeyboardInterrupt()):
        def flaky(s, d):
            if str(d).endswith("swu-signing.crt"):
                raise exc
            real(s, d)
        os.replace = flaky
        try:
            c.gen_leaf(t, "ecdsa-p384", "T"); raise AssertionError("did not fail")
        except type(exc):
            pass
        finally:
            os.replace = real
        assert (t / "swu-signing.key").read_bytes() == k0 and (t / "swu-signing.crt").read_bytes() == c0, exc
    def late(s, d):
        real(s, d)
        if str(d).endswith("swu-signing.crt"):
            raise KeyboardInterrupt
    os.replace = late
    try:
        c.gen_leaf(t, "ecdsa-p384", "T"); raise AssertionError("did not fail")
    except KeyboardInterrupt:
        pass
    finally:
        os.replace = real
    c.check_issued(t / "swu-signing.crt", t / "ca.crt")
    pair = [subprocess.run(["openssl", k, "-in", t / f, "-noout", "-pubkey"] if k == "x509" else
                           ["openssl", "pkey", "-in", t / f, "-pubout"], capture_output=True, check=True).stdout
            for k, f in (("x509", "swu-signing.crt"), ("pkey", "swu-signing.key"))]
    assert pair[0] == pair[1], "key and certificate match after a late interrupt"
    k0, c0 = (t / "swu-signing.key").read_bytes(), (t / "swu-signing.crt").read_bytes()
    c.gen_leaf(t, "ecdsa-p384", "T")
    assert (t / "swu-signing.key").read_bytes() != k0 and (t / "swu-signing.crt").read_bytes() != c0
    c.check_issued(t / "swu-signing.crt", t / "ca.crt")
    # no key copy outlives the run; a leftover from a SIGKILL is swept; signal handlers come back
    (t / ".pib-renew-dead").mkdir(); (t / ".pib-renew-dead/old.key").write_text("old secret")
    (t / "keep.me").write_text("x")
    before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)
    c.gen_leaf(t, "ecdsa-p384", "T")
    assert not list(t.glob(".pib-renew-*")), "stale and own work dirs removed"
    assert (t / "keep.me").read_text() == "x" and (t / "ca.key").is_file()
    assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)) == before, "handlers restored"
    k0, c0 = (t / "swu-signing.key").read_bytes(), (t / "swu-signing.crt").read_bytes()
    code = ("import os, signal, sys; sys.path.insert(0, %r); import pib.cli as c; from pathlib import Path\n"
            "real = os.replace\n"
            "def hit(s, d):\n"
            "    os.kill(os.getpid(), signal.SIGTERM); real(s, d)\n"
            "os.replace = hit\n"
            "c.gen_leaf(Path(%r), 'ecdsa-p384', 'T')\n") % (str(ROOT / "pib"), str(t))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 128 + signal.SIGTERM, (r.returncode, r.stderr)
    assert not list(t.glob(".pib-renew-*")), "SIGTERM mid-swap leaves no key copy"
    assert (t / "swu-signing.key").read_bytes() == k0 and (t / "swu-signing.crt").read_bytes() == c0, "old pair intact"
assert "keys/.pib-renew-*/" in c.GITIGNORE
with tempfile.TemporaryDirectory() as d:  # every private key pib writes is ignored, public ones are not
    subprocess.run(["git", "init", "-q", d], check=True); (Path(d) / ".gitignore").write_text(c.GITIGNORE)
    names = ["rot-key.pem", "troot-encryption.key", "troot-image.key", "fit-signing.key", "ca.crt"]
    r = subprocess.run(["git", "-C", d, "check-ignore", *(f"keys/{n}" for n in names)], capture_output=True, text=True)
    assert r.stdout.split() == [f"keys/{n}" for n in names[:-1]], r.stdout
# update_gitignore: a workspace from an older pib gains the missing lines once; the user's stay
with tempfile.TemporaryDirectory() as d:
    w = Path(d); g = w / ".gitignore"
    c.update_gitignore(w); assert g.read_text() == c.GITIGNORE, "none: pib's own"
    old = "# written by pib init: secrets and build output stay out of git\nkeys/*.key\nout/\nmine"  # no final newline
    g.write_text(old)
    for _ in range(2):
        c.update_gitignore(w)
        assert g.read_text() == old + "\nkeys/rot-key.pem\nkeys/*.secret.asc\nkeys/.pib-renew-*/\nbuild/\n", g.read_text()
    g.write_text(""); c.update_gitignore(w)
    assert g.read_text() == "\n".join(c.GITIGNORE.splitlines()[1:]) + "\n", "empty file: no stray blank line"
    # pib keys rot / troot update ./.gitignore for ./keys only: elsewhere they write none
    here = os.getcwd(); os.chdir(w)
    try:
        for cmd, out in ((c.cmd_keys_troot, "keys"), (c.cmd_keys_rot, str(w / "keys"))):
            g.write_text("mine\n")
            with contextlib.redirect_stdout(io.StringIO()):
                cmd(argparse.Namespace(out=out))
            assert g.read_text() == "mine\n" + c.GITIGNORE.split("\n", 1)[1], cmd
        g.unlink()
        for out in ("mykeys", str(w / "far/keys")):
            with contextlib.redirect_stdout(io.StringIO()):
                c.cmd_keys_troot(argparse.Namespace(out=out)); c.cmd_keys_rot(argparse.Namespace(out=out))
            assert not g.exists() and not (w / "far/.gitignore").exists(), out
        # a warning, not an error, when ./keys is for a flavor that does not use the tRoot keys
        for base, warns in (("palette", True), ("minimal", True), ("securepalette", False), (None, False)):
            shutil.rmtree(w / "keys", ignore_errors=True)
            (w / "image.yaml").write_text(f"base: {base}\n" if base else "release: 3.0.0\n")
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                c.cmd_keys_troot(argparse.Namespace(out="keys"))
            assert all((w / "keys" / n).is_file() for n in c.TROOT_KEYS), base
            want = f"pib: warning: image.yaml base is {base}; only securepalette builds use the tRoot keys\n"
            assert err.getvalue() == (want if warns else ""), (base, err.getvalue())
        for body in ("base: palette\n", None):  # --out elsewhere: image.yaml is not this key set's; none at all
            shutil.rmtree(w / "keys", ignore_errors=True)
            if body:
                (w / "image.yaml").write_text(body)
            else:
                (w / "image.yaml").unlink()
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                c.cmd_keys_troot(argparse.Namespace(out=str(w / "offline" if body else "keys")))
            assert err.getvalue() == "", (body, err.getvalue())
        shutil.rmtree(w / "keys"); (w / "image.yaml").write_text("signing: x\n")  # a broken image.yaml stops before any key is written
        assert dies(c.cmd_keys_troot, argparse.Namespace(out="keys")) == "pib: image.yaml: signing must be a mapping"
        assert not (w / "keys").exists(); (w / "image.yaml").unlink()
    finally:
        os.chdir(here)
# update_modalix.sh: the inactive boot partition is unmounted when postinst fails, and by postfailure
src = (ROOT / "configs/images/files/update_modalix.sh").read_text()
snip = src[src.index("\t\tbootmnt=$(mktemp -d)"):src.index("\t\tfatlabel ")]
func = src[src.index("release_boot() {"):src.index('echo "== Start $1 =="')]
STUBS = (  # a mount is a marker file M; findmnt lists the last mount point while M exists
    'mount() {{ echo mount >> $LOG; touch $D/M; }}\n'
    'umount() {{ echo umount >> $LOG; {ufail} rm -f $D/M "$1"/*; }}\n'
    'findmnt() {{ [ -f $D/M ] && cat $D/last; return 0; }}\n'
    'mktemp() {{ d=$(command mktemp -d); echo "$d" > $D/last; {chmod} echo "$d"; }}\n')
def run_boot(body, fail=False, ufail=False):
    with tempfile.TemporaryDirectory() as t:
        D = Path(t)
        script = (f'set -e\nLOG={D}/log\nD={t}\n: > $LOG\n' + STUBS.format(chmod='ln -s /dev/full "$d/dm-table.env";' if fail else "",
                  ufail="return 1;" if ufail else "") + 'inactive_boot=/dev/x dmoff=1 dmlen=2 clean_env=1 keep_ddr=0\n'
                  + func + body + 'echo done >> $LOG\n')
        r = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
        last = (D / "last").read_text().strip() if (D / "last").exists() else ""
        return r.returncode, (D / "log").read_text().split(), r.stderr, last
rc, steps, err, last = run_boot(snip)
assert (rc, steps) == (0, ["mount", "umount", "done"]), "clean run unmounts once and clears the trap"
assert not os.path.exists(last)
rc, steps, err, last = run_boot(snip, fail=True)
assert rc != 0 and steps == ["mount", "umount"], (rc, steps)  # a failed write still unmounts
assert not os.path.exists(last), "and removes the mount point"
rc, steps, err, last = run_boot(snip, fail=True, ufail=True)
assert rc != 0 and "could not unmount" in err and "before retrying" in err, err  # a busy mount is reported
# postfailure: whatever is still mounted from the inactive boot partition is unmounted first
fail_part = src[src.index("postfailure)"):]
assert fail_part.index("\t\trelease_boot\n") < fail_part.index("dd if=/dev/zero"), "postfailure calls release_boot"
rc, steps, err, last = run_boot('d=$(mktemp -d); mount /dev/x "$d"\nrelease_boot\n')
assert steps == ["mount", "umount", "done"], steps
rc, steps, err, last = run_boot("release_boot\n")
assert (rc, steps) == (0, ["done"]), "nothing mounted: nothing to do"
# postinst refuses a rootfs slot that is not exactly one linear dm segment
dmsnip = src[src.index("\t\tdm=$(dmsetup"):src.index("\t\tlvchange", src.index("\t\tdm=$(dmsetup"))]
for table, ok in (("0 8 linear 179:2 2048", True), ("0 8 linear 179:2 2048\n8 8 linear 179:2 9000", False),
                  ("0 8 striped 2 128 179:2 0 179:3 0", False), ("", False)):
    r = subprocess.run(["sh", "-c", 'set -e\nvg=v inactive=B\ndmsetup() { printf "%s" "$DM"; }\n' + dmsnip + 'echo "$dmoff $dmlen"'],
                       env={**os.environ, "DM": table}, capture_output=True, text=True)
    assert (r.returncode == 0) == ok and (r.stdout == "2048 8\n" if ok else "not one linear segment" in r.stderr), (table, r)
# PIB_CREDENTIALS: optional, validated up front, mounted by host/pib, read by base.sh with chpasswd -e
H = "$6$salt$" + "a" * 20
CREDS = tempfile.TemporaryDirectory()
def cred(text, name="credentials"):
    f = Path(CREDS.name) / name; f.write_text(text); os.environ["PIB_CREDENTIALS"] = str(f); return f
import contextlib, io
with contextlib.redirect_stderr(io.StringIO()) as e:
    assert c.check_credentials() is None
assert e.getvalue().startswith("pib: no PIB_CREDENTIALS: root and sima are locked") and e.getvalue().count("\n") == 1, e.getvalue()
os.environ["PIB_CREDENTIALS"] = "/nonexistent/credentials"; assert "not found" in dies(c.check_credentials)
LINE, ONE = ":{} must be root:<hash> or sima:<hash> with a $id$ crypt hash, not a password", " must hold exactly one root and one sima line"
for bad, want in ((f"root:root\nsima:{H}\n", LINE.format(1)), (f"root:{H}\n", ONE), (f"sima:{H}\n", ONE),
                  (f"root:{H}\nroot:{H}\nsima:{H}\n", ONE), (f"root:{H}\nsima:{H}\nbob:{H}\n", LINE.format(3)),
                  (f"root:!\nsima:{H}\n", LINE.format(1)), (f"root:{H}\n\nsima:{H}\n", LINE.format(2)),
                  (f"root:{H} \nsima:{H}\n", LINE.format(1)), ("", ONE)):
    f = cred(bad); assert dies(c.check_credentials) == f"pib: {f}{want}", (bad, dies(c.check_credentials))
cred(f"root:{H}\nsima:{H}\n"); c.check_credentials()
cred(f"sima:{H}\nroot:{H}", "a b"); assert "paths used in hooks" in dies(c.check_credentials), "space in path"
os.environ.pop("PIB_CREDENTIALS", None)
# host/pib mounts the file read-only and passes the container path, not the content
with tempfile.TemporaryDirectory() as t:
    t = Path(t); (t / "bin").mkdir(); (t / "keys").mkdir()
    (t / "bin/docker").write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n'); (t / "bin/docker").chmod(0o755)
    (t / "keys/cred.txt").write_text("secret\n"); (t / "aic.lic").write_text("licence\n"); (t / "aictool").write_text("x")
    for v in c.AIC_CFGS: (t / v).write_text("cfg")
    r = subprocess.run([str(ROOT / "host/pib"), "build"], cwd=t,
                       env={**os.environ, "PATH": f"{t}/bin:{os.environ['PATH']}", "PIB_CREDENTIALS": str(t / "keys/cred.txt"),
                            "PIB_AIC_LICENSE": str(t / "aic.lic"), "PIB_AICTOOL": str(t / "aictool"),
                            **{v: str(t / v) for v in c.AIC_CFGS}},
                       capture_output=True, text=True)
    args = r.stdout.split("\n")
    assert f"{t}/keys/cred.txt:/keys/PIB_CREDENTIALS:ro" in args and "PIB_CREDENTIALS=/keys/PIB_CREDENTIALS" in args, args
    assert f"{t}/aic.lic:/keys/PIB_AIC_LICENSE:ro" in args and "PIB_AIC_LICENSE=/keys/PIB_AIC_LICENSE" in args, args
    assert f"{t}/aictool:/keys/PIB_AICTOOL:ro" in args and "PIB_AICTOOL=/keys/PIB_AICTOOL" in args, args
    for v in c.AIC_CFGS:
        assert f"{t}/{v}:/keys/{v}:ro" in args and f"{v}=/keys/{v}" in args, args
    assert "secret" not in r.stdout and not any(a.startswith(f"{t}/keys:") for a in args), "only the file is mounted"
    r = subprocess.run([str(ROOT / "host/pib"), "verify"], cwd=t,  # verify runs aictool too, without the credentials
                       env={**os.environ, "PATH": f"{t}/bin:{os.environ['PATH']}", "PIB_CREDENTIALS": str(t / "keys/cred.txt"),
                            "PIB_AICTOOL": str(t / "aictool")}, capture_output=True, text=True)
    args = r.stdout.split("\n")
    assert f"{t}/aictool:/keys/PIB_AICTOOL:ro" in args and not any("PIB_CREDENTIALS" in a for a in args), args
    # RELEASE is the one place the release is set: one <major>.<minor>.<patch> line
    rel = (ROOT / "RELEASE").read_text()
    assert re.fullmatch(r"\d+\.\d+\.\d+\n", rel), rel
    # CODENAME is the one place the eLxr suite is set; the image configs include both files
    assert re.fullmatch(r"[a-z][a-z0-9]*\n", (ROOT / "CODENAME").read_text())
    for f in sorted((ROOT / "configs/images").glob("image-*-modalix.yaml")):
        head = f.read_text().splitlines()[5:7]
        assert head == ["version: ${include:/etc/pib-release}", "codename: ${include:/etc/pib-codename}"], (f, head)
    assert "ARG CODENAME" not in (ROOT / "Dockerfile").read_text(), "the suite is set only in CODENAME"
    (t / "copy").mkdir(); shutil.copy(ROOT / "host/pib", t / "copy/pib")
    e = {k: v for k, v in os.environ.items() if k not in ("SIMA_RELEASE", "PIB_IMAGE", "PIB_CREDENTIALS")}
    for shim, env, tag in ((ROOT / "host/pib", {}, "ghcr.io/sima-neat/palette-image-builder:latest"),
                           (t / "copy/pib", {}, "ghcr.io/sima-neat/palette-image-builder:latest"),
                           (t / "copy/pib", {"PIB_IMAGE": "reg/x:7"}, "reg/x:7")):
        r = subprocess.run([str(shim), "verify"], cwd=t, capture_output=True, text=True,
                           env={**e, **env, "PATH": f"{t}/bin:{os.environ['PATH']}"})
        assert r.returncode == 0 and r.stdout.split("\n")[-4:-1] == [tag, "pib", "verify"], (r.stdout, r.stderr)
        assert "--privileged" not in r.stdout
    for missing in (t / "keys/none", t / "keys"):
        r = subprocess.run([str(ROOT / "host/pib"), "sign"], cwd=t, capture_output=True, text=True,
                           env={**os.environ, "PATH": f"{t}/bin:{os.environ['PATH']}", "SWU_SIGNING_KEY": str(missing)})
        assert r.returncode == 1 and r.stdout == "" and f"SWU_SIGNING_KEY: {missing} is not a file" in r.stderr, r
    # pcscd: a socket in a temp dir stands in for the host's, so every branch runs on any machine
    (t / "pcscd").mkdir(); (t / "nopcscd").mkdir()
    sk = socket.socket(socket.AF_UNIX); sk.bind(str(t / "pcscd/pcscd.comm"))
    M, KEY, CRT = f"{t}/pcscd:/run/pcscd:ro", "pkcs11:token=t;object=k", "pkcs11:object=c"
    def shim(argv, **env):  # a None value removes the variable
        env = {k: v for k, v in {**e, "PATH": f"{t}/bin:{os.environ['PATH']}", **env}.items() if v is not None}
        r = subprocess.run([str(ROOT / "host/pib"), *argv], cwd=t, capture_output=True, text=True, env=env)
        assert r.returncode == 0 and r.stderr == "", r
        return r.stdout.split("\n")
    for argv, env, mounts, passed in (
            # every pib sign gets the socket, however the key reaches it (--key, image.yaml, --pkcs)
            (["sign"], {"SWU_SIGNING_KEY": KEY}, 1, [f"SWU_SIGNING_KEY={KEY}"]),
            (["sign"], {"SWU_SIGNING_KEY": str(t / "keys/cred.txt")}, 1, ["SWU_SIGNING_KEY=/keys/SWU_SIGNING_KEY"]),
            (["sign", "--pkcs11", KEY, "x.swu"], {}, 1, []),
            (["sign"], {}, 1, []),
            # two URIs share one mount: docker refuses a duplicate mount point
            (["sign"], {"SWU_SIGNING_KEY": KEY, "SWU_SIGNING_CERT": CRT}, 1,
             [f"SWU_SIGNING_KEY={KEY}", f"SWU_SIGNING_CERT={CRT}"]),
            # a relative PIB_PCSCD_DIR is mounted by its absolute path, not as a named volume
            (["sign"], {"PIB_PCSCD_DIR": "pcscd"}, 1, []),
            (["sign"], {"SWU_SIGNING_KEY": KEY, "PIB_PCSCD_DIR": str(t / "nopcscd")}, 0, [f"SWU_SIGNING_KEY={KEY}"]),
            (["sign"], {"PIB_PCSCD_DIR": str(t / "missing")}, 0, []),
            (["sign"], {"PIB_PCSCD_DIR": "missing"}, 0, []),
            (["sign"], {"PIB_PCSCD_DIR": "pcscd", "CDPATH": str(t)}, 1, []),  # cd prints the path
            # the default is the host's /run/pcscd, mounted only where its socket is up
            (["sign"], {"PIB_PCSCD_DIR": None},
             ["/run/pcscd:/run/pcscd:ro"] if Path("/run/pcscd/pcscd.comm").is_socket() else [], []),
            # each variable reaches only the command that reads it
            (["sign"], {"PIB_CREDENTIALS": str(t / "keys/cred.txt")}, 1, []),
            (["build"], {"SWU_SIGNING_KEY": KEY, "SWU_SIGNING_CERT": str(t / "keys/cred.txt")}, 0, []),
            (["build", "--pkcs11", KEY], {}, 0, []),
            (["verify"], {"SWU_SIGNING_KEY": KEY, "PIB_CREDENTIALS": str(t / "keys/cred.txt")}, 0, []),
            (["--version"], {"SWU_SIGNING_KEY": KEY}, 0, []),
            ([], {"SWU_SIGNING_KEY": KEY}, 0, [])):
        args = shim(argv, **{"PIB_PCSCD_DIR": str(t / "pcscd"), **env})
        want = [M] * mounts if isinstance(mounts, int) else mounts
        assert [a for a in args if a.endswith(":/run/pcscd:ro")] == want, (argv, env, args)
        assert [a for a in args if a.startswith(("SWU_", "PIB_CREDENTIALS="))] == passed, (argv, env, args)
        assert any(a.startswith(f"{t}/keys/") for a in args) == any("=/keys/" in a for a in passed), (argv, env, args)
    sk.close()
hook = (ROOT / "configs/images/hooks/base.sh").read_text()
assert all(" chpasswd" not in ln or "chpasswd -e" in ln for ln in hook.splitlines()), "no password in the hook"
snip = hook[hook.index("if [ -n \"${PIB_CREDENTIALS"):hook.index("chroot \"$1\" usermod -a -G sima root")].replace('"$1"', "/r")
def hook_run(env):
    return subprocess.run(["sh", "-c", 'chroot() { echo "chroot $*"; cat; }\nset -e\n' + snip + 'echo reached'],
                          env={"PATH": os.environ["PATH"], **env}, stdin=subprocess.DEVNULL, capture_output=True, text=True)
r = hook_run({})
assert r.returncode == 0 and r.stdout == "reached\n", r
f = cred(f"root:{H}\nsima:{H}\n"); os.environ.pop("PIB_CREDENTIALS")
r = hook_run({"PIB_CREDENTIALS": str(f)})
assert r.returncode == 0 and r.stdout.split("\n")[0] == "chroot /r chpasswd -e" and f"root:{H}" in r.stdout, r
# SSH: no root password login, no host keys in the image, each board makes its own on first boot
unit = (ROOT / "configs/images/overlay/simaai/usr/lib/systemd/system/simaai-ssh-hostkeys.service").read_text()
assert "PermitRootLogin yes" not in hook, "root keeps the default prohibit-password"
assert hook.rstrip().endswith('rm -f "$1"/etc/ssh/ssh_host_*'), "host keys removed last, after every package is configured"
assert 'systemctl enable --root="$1" simaai-ssh-hostkeys' in hook
assert "Before=ssh.service" in unit and "ExecStart=/usr/bin/ssh-keygen -A" in unit and "WantedBy=ssh.service" in unit
# --supplier: checked before anything else; empty means SiMa.ai
with tempfile.TemporaryDirectory() as t:
    here = os.getcwd(); os.chdir(t)
    try:
        for bad in ("  ", "a\nb", "a\tb", "a\x7f", "a\x85b", "a\u2028b", "a\u2029b", "x" * 257, "a${x}"):
            assert "--supplier must be" in dies(c.cmd_build, argparse.Namespace(supplier=bad, dev=False)), repr(bad)
        for ok in (None, "", "x" * 256, "Acme's $HOME `x` Corp"):
            assert "image.yaml" in dies(c.cmd_build, argparse.Namespace(supplier=ok, dev=False)), repr(ok)
    finally:
        os.chdir(here)
# the shipped sw-description lists the SBOM; a customer one must too
M = {"rootfs.ext4.gz", "boot.vfat.gz", "boot0.be", "swu-os-marker", "sbom.cdx.json", "update_modalix.sh"}
SWD = (ROOT / "configs/images/files/sw-description").read_text()
c.check_description(SWD, M)
assert ("sbom.cdx.json", "@@sbom.cdx.json@@") in list(c.artifacts(SWD))
d = 'software = { version = "@@VERSION@@"; hardware-compatibility: [ @@HW_COMPAT@@ ];\n'
b0 = '{ filename = "boot0.be"; sha256 = "@@boot0.be@@"; }\n'
sb = '{ filename = "sbom.cdx.json"; sha256 = "@@sbom.cdx.json@@"; }\n'
assert "must list sbom.cdx.json" in dies(c.check_description, d + b0 + "}", M)
assert "must list boot0.be" in dies(c.check_description, d + sb + "}", M)
assert "must be @@sbom.cdx.json@@" in dies(c.check_description, d + b0 + sb.replace("@@sbom", "@@x") + "}", M)
assert "does not carry" in dies(c.check_description, d + b0 + sb + "}", M - {"sbom.cdx.json"})
c.check_description(d + b0 + sb + "}", M)
# stages: SBOM made after the unpack, copied into the tree before the cpio and ext4 are made,
# and packed into the swu as sbom.cdx.json
import yaml
st = yaml.safe_load((ROOT / "configs/images/image-stages.yaml").read_text())["install"]
names = [s["name"] for s in st]
i = {k: next(n for n, s in enumerate(names) if s.startswith(k)) for k in (
    "Unpack the rootfs", "Generate CycloneDX", "Generate CPIO", "Create rootfs file system", "Generate SWUpdate")}
assert list(i.values()) == sorted(i.values()), i
sbom_cmds = st[i["Generate CycloneDX"]]["options"]["commands"]
assert sbom_cmds[1].startswith("install -D -m 0644 ${params.sbom} ${params.rootfs}/usr/share/doc/sbom/")
assert {"src": "${params.sbom}", "name": "sbom.cdx.json"} in st[i["Generate SWUpdate"]]["options"]["files"]
# write_effective(): the supplier reaches debsbom as one shell word, exactly as given
with tempfile.TemporaryDirectory() as t:
    ws = Path(t); img = ws / "configs/images"; (ws / "ca.crt").write_text("ca")
    for o in ("elxr", "simaai"): (img / "overlay" / o).mkdir(parents=True)
    for f in ("image-minimal-modalix.yaml", "image-params.yaml", "image-stages.yaml"):
        shutil.copy(ROOT / "configs/images" / f, img)
    cfg = {"base": "minimal", "target": "modalix", "version": "3.0.0.1", "release": "3.0.0"}
    for sup in ("SiMa.ai", "Acme's $HOME `x` Corp", "Société Générale", "-Acme"):
        c.write_effective(ws, cfg, "3.0.0.1", ws / "ca.crt", [], None, sup)
        st2 = yaml.safe_load((ws / "configs/images/pib-stages.yaml").read_text())["install"]
        cmd = next(s for s in st2 if s["name"].startswith("Generate CycloneDX"))["options"]["commands"][0]
        assert [w for w in shlex.split(cmd) if w.startswith("--distro-supplier")] == ["--distro-supplier=" + sup], cmd
        r = subprocess.run(["sh", "-c", "printf %s " + shlex.quote(sup)], capture_output=True, text=True)
        assert r.stdout == sup, r
    # packages.add/remove: lists of names only; null is empty
    for bad in (True, 5, 5.0, "x", {"a": 1}, [1], [None]):
        for k in ("add", "remove"):
            assert dies(c.write_effective, ws, {**cfg, "packages": {k: bad}}, "3.0.0.1", ws / "ca.crt", [], None, "S") == \
                "pib: packages.add/remove must be lists of package names", (k, bad)
    for pk in ({"add": None, "remove": None}, {"add": [], "remove": []}):
        c.write_effective(ws, {**cfg, "packages": pk, "overlay": None}, "3.0.0.1", ws / "ca.crt", [], None, "S")
        assert (ws / "configs/images/pib-params.yaml").read_text() == (img / "image-params.yaml").read_text(), pk
    c.write_effective(ws, {**cfg, "packages": {"add": ["a"], "remove": ["b"]}}, "3.0.0.1", ws / "ca.crt", [], None, "S")
    assert re.search(r'^packages_minimal: \$\{concat:.*,\["a","b-"\]\}$', (ws / "configs/images/pib-params.yaml").read_text(), re.M)
# write_manifest(): records the supplier
with tempfile.TemporaryDirectory() as t:
    ws = Path(t); out = ws / "out"; out.mkdir(); (ws / "build").mkdir()
    stem = "elxr-minimal-modalix-3.0.0.1-"
    (out / (stem + "agate-arm64-boot0.be")).write_bytes(b"b0")
    (ws / "build/packages.json").write_text(json.dumps([{"name": "troot-modalix", "version": "3.0.0", "origin": "sima"}]))
    real = c.release_boot0_md5
    c.release_boot0_md5 = lambda spec, cfg: hashlib.md5(b"b0").hexdigest()
    try:
        assert c.write_manifest(ws, out, {"release": "3.0.0"}, "3.0.0.1", stem, "Acme Corp") is None
    finally:
        c.release_boot0_md5 = real
    m = json.loads((out / (stem + "agate-arm64.manifest.json")).read_text())
    assert m["supplier"] == "Acme Corp" and m["boot0"]["package"] == "troot-modalix 3.0.0 (sima)", m
# write_manifest(): no package list or boot0.be, several tRoot packages, no tRoot, the secure tRoot
with tempfile.TemporaryDirectory() as t:
    ws = Path(t); out = ws / "out"; out.mkdir(); (ws / "build").mkdir()
    stem, man = "elxr-minimal-modalix-3.0.0.1-", out / "elxr-minimal-modalix-3.0.0.1-agate-arm64.manifest.json"
    b0 = out / (stem + "agate-arm64-boot0.be"); pk = ws / "build/packages.json"
    asked = []
    real = c.release_boot0_md5
    c.release_boot0_md5 = lambda spec, cfg: asked.append(spec) or hashlib.md5(b"b0").hexdigest()
    wm = lambda: c.write_manifest(ws, out, {"release": "3.0.0"}, "3.0.0.1", stem, "S")
    NONE = "pib: the build left no package list or boot0.be to check"
    try:
        assert dies(wm) == NONE, "no boot0.be"
        b0.write_bytes(b"b0"); assert dies(wm) == NONE, "no packages.json"
        pk.write_text("[]"); (out / (stem + "agate-arm64-boot0.bex")).write_bytes(b"x")
        (out / (stem + "trixie-arm64-boot0.be")).write_bytes(b"b0"); assert dies(wm) == NONE, "two boot0.be"
        (out / (stem + "trixie-arm64-boot0.be")).unlink()
        T = lambda n, v="3": {"name": n, "version": v, "origin": "sima"}
        pk.write_text(json.dumps([T("troot-modalix"), T("troot-modalix-secure"), T("bash")]))
        assert dies(wm) == "pib: the image holds more than one tRoot package: troot-modalix, troot-modalix-secure"
        assert not man.exists() and asked == [], "nothing written, nothing asked"
        pk.write_text(json.dumps([T("bash")])); wm()
        assert asked == ["troot-modalix"] and json.loads(man.read_text())["boot0"]["package"] == "unknown"
        pk.write_text(json.dumps([T("troot-modalix-secure", "3.0.1"), T("bash")])); wm()
        assert asked[-1] == "troot-modalix-secure=3.0.1"
        assert json.loads(man.read_text())["boot0"]["package"] == "troot-modalix-secure 3.0.1 (sima)"
    finally:
        c.release_boot0_md5 = real
# entrypoint: only "pib build" and a shell get the build set-up; other pib commands run at once
ep = (ROOT / "entrypoint.sh").read_text()
case = ep[ep.index('case "${1:-} ${2:-}" in'):ep.index("# --- arm64 emulation")]
# Emulation setup has its own kernel-boundary tests; isolate dispatch here.
case = case.replace("python3 -m pib.emulation", "true")
case = case.replace("/usr/local/lib/pib/sbp-setup", "/nonexistent/sbp-setup")  # the image has it: never run it here
with tempfile.TemporaryDirectory() as t:
    (Path(t) / "pib").write_text('#!/bin/sh\necho "ran $*"\n'); (Path(t) / "pib").chmod(0o755)
    for argv, want in ((["pib", "sign", "x"], "ran sign x\n"), (["pib", "verify"], "ran verify\n"),
                       (["pib", "build", "--dev"], "setup\n"), (["pib", "build"], "setup\n"), (["bash"], "setup\n"), (["bash", "-c", "x"], "setup\n"),
                        (["pib", "builder"], "ran builder\n"),
                        # pib package never gets the build set-up; without its own set-up it runs as is
                        (["pib", "package", "-p", "linux"], "ran package -p linux\n"),
                        (["pib", "package"], "ran package\n"), (["pib", "package", "--help"], "ran package --help\n")):
        r = subprocess.run(["bash", "-c", case + "echo setup", "ep", *argv], capture_output=True, text=True,
                           env={"PATH": f"{t}:{os.environ['PATH']}"})
        assert r.stdout == want, (argv, r.stdout, r.stderr)
    # pib package's own set-up (sbp/setup.sh) runs first, also for --list; help and a bare
    # "pib package", a usage error, need none
    setup = Path(t) / "sbp-setup"
    setup.write_text('#!/bin/sh\necho "sbp-setup $*"\n'); setup.chmod(0o755)
    sbp_case = ep[ep.index('case "${1:-} ${2:-}" in'):ep.index("# --- arm64 emulation")].replace(
        "python3 -m pib.emulation", "true").replace("/usr/local/lib/pib/sbp-setup", str(setup))
    for argv, want in ((["pib", "package", "-p", "linux"], "sbp-setup pib package -p linux\n"),
                       (["pib", "package", "--list"], "sbp-setup pib package --list\n"),
                       (["pib", "package", "--list", "--debug"], "sbp-setup pib package --list --debug\n"),
                       (["pib", "package", "--help"], "ran package --help\n"), (["pib", "package"], "ran package\n"),
                       (["pib", "package", "-h"], "ran package -h\n"),
                       (["pib", "package", "--list", "--help"], "ran package --list --help\n"),
                       (["pib", "package", "-p", "linux", "-h"], "ran package -p linux -h\n")):
        r = subprocess.run(["bash", "-c", sbp_case + "echo setup", "ep", *argv], capture_output=True, text=True,
                           env={"PATH": f"{t}:{os.environ['PATH']}"})
        assert r.stdout == want, (argv, r.stdout, r.stderr)
# update_modalix.sh: preinst drops a boot0.be or OS marker left in /tmp before swupdate writes this bundle's
pre = src[src.index("preinst)\n"):src.index("postinst)\n")]
assert pre.index('rm -f "$BOOT0" "$OSMARK"') < pre.index("resolve_slots"), "cleared first"
with tempfile.TemporaryDirectory() as t:
    b0, osm = Path(t) / "boot0.be", Path(t) / "os"; b0.write_text("stale"); osm.write_text("stale")
    r = subprocess.run(["sh", "-c", f'BOOT0={b0} OSMARK={osm}\n' + pre.split("\n", 3)[2] + "\n"], capture_output=True, text=True)
    assert r.returncode == 0 and not b0.exists() and not osm.exists(), r
# update_modalix.sh: a /tmp flag or staged file counts only if root owns it; every use goes through by_root
fn = src[src.index("by_root() {"):src.index("\n", src.index("by_root() {"))]
for f, mine in (("/dev/null", False), ("/etc/hostname", False), (__file__, True), ("/nonexistent", False)):
    r = subprocess.run(["sh", "-c", fn + '\nby_root "$1"', "-", f], capture_output=True)
    want = Path(f).is_file() and Path(f).stat().st_uid == os.geteuid()
    assert (r.returncode == 0) == want and (want == mine or os.geteuid() == 0), (f, r)
with tempfile.TemporaryDirectory() as t:  # a link to a file it owns: the link counts, not the target
    own, sym, hard = Path(t) / "own", Path(t) / "sym", Path(t) / "hard"
    own.write_text("x"); sym.symlink_to(own); os.link(own, hard)
    by = lambda f: subprocess.run(["sh", "-c", fn + '\nby_root "$1"', "-", f]).returncode == 0  # noqa: E731
    assert not by(sym) and not by(hard) and not by(own), "symlink, hard link, and the file it doubles"
    hard.unlink(); assert by(own) and not by(sym)
assert not re.search(r"\[ -f (/tmp/|\"\$BOOT0|\"\$OSMARK)", src), "a /tmp file tested without by_root"
assert src.count("by_root ") == 6
# update_modalix.sh: preinst refuses while the running slot is unconfirmed and the other slot is its rollback
cc = src[src.index("check_confirmed() {"):src.index("\n}\n", src.index("check_confirmed() {")) + 3]
def ab(run, nxt, valid, upg):  # simaai-trootctl get-active-slot, as it prints it
    return (f"running slot        : {run}\nnext-boot slot (CB) : {nxt}\nslots valid         : {valid}\n"
            "upgrade_available   : " + ("yes (run 'upgrade-flag clr' after a good boot)" if upg else "no") + "\n")
with tempfile.TemporaryDirectory() as t:  # a PATH stub: dash rejects a function named simaai-trootctl
    (Path(t) / "simaai-trootctl").write_text('#!/bin/sh\nprintf "%s" "$OUT"\nexit $RC\n')
    (Path(t) / "simaai-trootctl").chmod(0o755)
    for out, rc, ok in ((ab("A", "A", "A,B", True), 0, False), (ab("B", "B", "A,B", True), 0, False),
                        ("", 0, False), (ab("A", "A", "A,B", True), 1, False),
                        ("running slot: B\n  control block: valid A, valid B, upgrade_available: yes\n", 0, False),
                        (ab("A", "A", "A,B", False), 0, True), (ab("A", "B", "A,B", True), 0, True),
                        (ab("B", "B", "B", True), 0, True),
                        ("running slot        : A\ncontrol block       : blank/invalid -> factory (boots slot A)\n", 0, True)):
        r = subprocess.run(["sh", "-c", cc + "check_confirmed"], capture_output=True, text=True,
                           env={"PATH": f"{t}:{os.environ['PATH']}", "OUT": out, "RC": str(rc)})
        assert (r.returncode == 0) == ok and (ok or "refus" in r.stderr or "upgrade-flag clr" in r.stderr), (out, rc, r)
# check_debs: unsigned, wrong architecture, two of one boot package, none at all
with tempfile.TemporaryDirectory() as d:
    ws = Path(d); (ws / c.DEBS).mkdir(); cfg = {"target": "modalix", "debs": {"key": "k"}}
    assert c.check_debs(ws, {"target": "modalix"}) == [], "no debs, no key needed"
    (ws / c.DEBS / "a.deb").write_text("x"); (ws / c.DEBS / "b.deb").write_text("x")
    assert dies(c.check_debs, ws, {"target": "modalix"}) == "pib: custom .debs must be signed: set debs.key in image.yaml"
    CTRL = {"a.deb": "Package: linux-image-6.18-modalix\nVersion: 1\nArchitecture: arm64\n",
            "b.deb": "Package: linux-image-6.19-modalix\nVersion: 2\nArchitecture: all\n"}
    real = c.check_deb_signature, c.run
    try:
        c.check_deb_signature = lambda *a: None
        c.run = lambda cmd, **k: CTRL[Path(cmd[2]).name]
        assert "custom-debs/ holds more than one kernel package: linux-image-6.18-modalix, linux-image-6.19-modalix" \
            in dies(c.check_debs, ws, cfg)
        CTRL["b.deb"] = "Package: x\nVersion: 2\nArchitecture: amd64\n"
        assert dies(c.check_debs, ws, cfg) == "pib: b.deb is for amd64, not arm64"
        CTRL["b.deb"] = "Package: x\nVersion: 2\nArchitecture: all\n"
        assert c.check_debs(ws, cfg) == [("linux-image-6.18-modalix", "1"), ("x", "2")]
    finally:
        c.check_deb_signature, c.run = real
# check_repo: needs the container's codename and published repo, and every custom deb in it
with tempfile.TemporaryDirectory() as d:
    os.environ["PIB_REPO_DIR"] = d; os.environ.pop("PIB_CODENAME", None)
    try:
        assert "/etc/pib-codename is missing" in dies(c.check_repo, [])
        os.environ["PIB_CODENAME"] = "agate"
        assert dies(c.check_repo, []) == f"pib: local repo {d}/dists/agate is not published; start via the entrypoint"
        dist = Path(d) / "dists/agate"; (dist / "non-free/binary-arm64").mkdir(parents=True); (dist / "Release").write_text("r")
        c.check_repo([])
        assert "x 2 is missing from the local repo" in dies(c.check_repo, [("x", "2")]), "empty index"
        (dist / "non-free/binary-arm64/Packages").write_text("Package: x\nVersion: 1\n\nPackage: y\nVersion: 2\n")
        c.check_repo([("x", "1"), ("y", "2")])
        assert "x 2 is missing" in dies(c.check_repo, [("x", "2")]), "other version"
    finally:
        os.environ.pop("PIB_REPO_DIR"); os.environ.pop("PIB_CODENAME", None)
# container_codename() and sima_release_line(): /etc/pib-codename wins over PIB_CODENAME; sima_source wins over both
with tempfile.TemporaryDirectory() as d:
    saved = {k: os.environ.pop(k, None) for k in ("PIB_CODENAME", "PIB_SIMA_APT_URL", "MIRROR_1")}
    try:
        assert c.container_codename() is None
        assert "PIB_SIMA_APT_URL or /etc/pib-codename is missing" in dies(c.sima_release_line, {})
        assert c.sima_release_line({"sima_source": "deb http://m.example/x s non-free"}) == "deb http://m.example/x s non-free"
        os.environ.update(PIB_CODENAME="envsuite", PIB_SIMA_APT_URL="https://r.example/rel")
        assert c.sima_release_line({}) == "deb [signed-by=/usr/share/keyrings/simaai-public.gpg] https://r.example/rel envsuite non-free"
        assert c.sima_release_line({"sima_source": ""}) == c.sima_release_line({}), "empty sima_source is unset"
        c.CODENAME_FILE = Path(d) / "pib-codename"; c.CODENAME_FILE.write_text("filesuite\n")
        assert c.container_codename() == "filesuite"
        assert c.sima_release_line({}).endswith(" https://r.example/rel filesuite non-free")
        os.environ["MIRROR_1"] = "deb http://ignored/ x non-free"
        assert c.sima_release_line({}).endswith(" filesuite non-free"), "MIRROR_1 in pib's own env is not read"
        assert c.sima_release_line({"sima_source": "deb http://m.example/x s non-free"}) == "deb http://m.example/x s non-free"
    finally:
        c.CODENAME_FILE = TEST_CODENAME_FILE
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None: os.environ[k] = v
# cmd_clean: this workspace's elxr-*-<target>-*.img by inode, deleted backing files too; --yes deactivates and detaches
with tempfile.TemporaryDirectory() as d:
    calls = []
    (Path(d) / "out").mkdir()
    def ino(n):
        f = Path(d) / "out" / n; f.touch(); s = f.stat(); return f"{os.major(s.st_dev)}:{os.minor(s.st_dev)} {s.st_ino}"
    mine, other = ino("elxr-minimal-modalix-3.0.0.1-agate-arm64.img"), ino("elxr-minimal-other-3.0.0.1-agate-arm64.img")
    LOOPS = (f"/dev/loop7 {mine} /workspace/out/elxr-minimal-modalix-3.0.0.1-agate-arm64.img\n"
             "/dev/loop8 8:1 99 /w2/x/elxr-palette-modalix-3.0.0.2-agate-arm64.img (deleted)\n"
             "/dev/loop6 8:1 98 /workspace/out/elxr-minimal-modalix-3.0.0.1-agate-arm64.img\n"
             f"/dev/loop9 {other} /workspace/out/elxr-minimal-other-3.0.0.1-agate-arm64.img\n"
             "/dev/loop10 8:1 97 /var/lib/snapd/core.snap\n/dev/loop11\n")
    cwd = os.getcwd(); os.chdir(d)
    def fake_clean(cmd, **k):
        calls.append(cmd); return LOOPS if cmd[0] == "losetup" and "-l" in cmd else ""
    saved = c.run, c.load_config, c.subprocess.run
    def fake_sp(cmd, *a, **k):
        assert cmd[:2] == ["pvs", "--noheadings"], cmd; return subprocess.CompletedProcess(cmd, 0, "  vgA\n  vgA\n", "")
    try:
        c.run, c.load_config, c.subprocess.run = fake_clean, lambda ws: {"target": "modalix"}, fake_sp
        real_glob = Path.glob
        Path.glob = lambda self, pat: iter([Path(f"/dev/{pat[:-1]}1")]) if str(self) == "/dev" else real_glob(self, pat)
        with contextlib.redirect_stdout(io.StringIO()) as o:
            c.cmd_clean(argparse.Namespace(yes=False))
        assert o.getvalue() == ("pib: would deactivate vgA and detach /dev/loop7\npib: would deactivate vgA and detach /dev/loop8\n"
                                "pib: run 'pib clean --yes' to do this (stop running builds first)\n"), o.getvalue()
        assert [x for x in calls if x[0] != "losetup"] == [], "a dry run changes nothing"
        calls.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            c.cmd_clean(argparse.Namespace(yes=True))
        assert calls[1:] == [["vgchange", "-an", "vgA"], ["losetup", "-d", "/dev/loop7"],
                             ["vgchange", "-an", "vgA"], ["losetup", "-d", "/dev/loop8"]], calls
        LOOPS = f"/dev/loop9 {other} /workspace/out/elxr-minimal-other-3.0.0.1-agate-arm64.img\n"
        with contextlib.redirect_stdout(io.StringIO()) as o:
            c.cmd_clean(argparse.Namespace(yes=True))
        assert o.getvalue() == "pib: nothing to clean\n"
    finally:
        Path.glob = real_glob; os.chdir(cwd)
        c.run, c.load_config, c.subprocess.run = saved
# cmd_diff: + added, - removed, ~ changed, between an SBOM and a 'package version' list
with tempfile.TemporaryDirectory() as d:
    img, ref = Path(d) / "i.cdx.json", Path(d) / "ref.txt"
    img.write_text(json.dumps({"components": [{"name": "a", "version": "2"}, {"name": "b", "version": "1"},
                                              {"name": "new", "version": "1"}]}))
    ref.write_text("a 1\nb 1\ngone 3\n\njunk\n")
    with contextlib.redirect_stdout(io.StringIO()) as o:
        c.cmd_diff(argparse.Namespace(image=str(img), against=str(ref)))
    assert o.getvalue() == "~ a 1 -> 2\n- gone 3\n+ new 1\n", o.getvalue()
    with contextlib.redirect_stdout(io.StringIO()) as o:
        c.cmd_diff(argparse.Namespace(image=str(img), against=str(img)))
    assert o.getvalue() == "", "same file: no difference"
# keys init refuses any existing key file; keys renew needs the CA and reports a write failure
with tempfile.TemporaryDirectory() as d:
    k = Path(d) / "k"
    with contextlib.redirect_stdout(io.StringIO()):
        c.cmd_keys_init(argparse.Namespace(out=str(k), algo="ec", cn="T"))
    assert sorted(p.name for p in k.iterdir()) == sorted(["ca.key", "ca.crt", "swu-signing.key", "swu-signing.crt",
                                                         "debs-signing.asc", "debs-signing.secret.asc"])
    c.check_issued(k / "swu-signing.crt", k / "ca.crt")
    for name in ("ca.crt", "swu-signing.key", "debs-signing.asc"):
        e = Path(d) / "e"; e.mkdir(exist_ok=True); (e / name).write_text("mine")
        assert dies(c.cmd_keys_init, argparse.Namespace(out=str(e), algo="ec", cn="T")) == f"pib: {e}/{name} exists; refusing to overwrite keys"
        assert (e / name).read_text() == "mine" and len(list(e.iterdir())) == 1; (e / name).unlink()
    (k / "ca.key").rename(Path(d) / "ca.key")
    assert dies(c.cmd_keys_renew, argparse.Namespace(out=str(k), algo="ec", cn="T")) == f"pib: {k}/ca.key not found; a new signing leaf needs the CA"
    (Path(d) / "ca.key").rename(k / "ca.key")
    real = c.gen_leaf
    try:
        c.gen_leaf = lambda *a: (_ for _ in ()).throw(OSError("disk full"))
        assert dies(c.cmd_keys_renew, argparse.Namespace(out=str(k), algo="ec", cn="T")) == "pib: cannot write the new signing leaf: disk full"
    finally:
        c.gen_leaf = real
    old = (k / "swu-signing.crt").read_bytes()
    with contextlib.redirect_stdout(io.StringIO()):
        c.cmd_keys_renew(argparse.Namespace(out=str(k), algo="ec", cn="T"))
    assert (k / "swu-signing.crt").read_bytes() != old; c.check_issued(k / "swu-signing.crt", k / "ca.crt")
# keys rot / keys troot: new keys, mode 600, never overwritten; read_troot_key's refusals
with tempfile.TemporaryDirectory() as d:
    k = Path(d) / "keys"
    with contextlib.redirect_stdout(io.StringIO()) as o:
        c.cmd_keys_rot(argparse.Namespace(out=str(k))); c.cmd_keys_troot(argparse.Namespace(out=str(k)))
    der = subprocess.run(["openssl", "pkey", "-in", k / "rot-key.pem", "-pubout", "-outform", "DER"],
                         capture_output=True, check=True).stdout
    assert c.rotpk(k / "rot-key.pem") == hashlib.sha256(der).hexdigest() in o.getvalue()
    pkf, ik = (c.read_troot_key(k / n) for n in c.TROOT_KEYS)
    assert pkf != ik and all(re.fullmatch(r"[0-9a-f]{32}", x) for x in (pkf, ik))
    for n in ("rot-key.pem", *c.TROOT_KEYS):
        assert (k / n).stat().st_mode & 0o777 == 0o600, n
    keep = {p.name: p.read_bytes() for p in k.iterdir()}
    assert "refusing to overwrite the ROT key" in dies(c.cmd_keys_rot, argparse.Namespace(out=str(k)))
    (k / c.TROOT_KEYS[0]).unlink(); del keep[c.TROOT_KEYS[0]]
    assert "refusing to overwrite keys a board may be fused with" in dies(c.cmd_keys_troot, argparse.Namespace(out=str(k)))
    assert {p.name: p.read_bytes() for p in k.iterdir()} == keep, "an existing key stays as it was"
    f = k / "x.hex"
    assert "not found (pib keys troot creates it)" in dies(c.read_troot_key, f)
    for bad in ("", "0" * 31, "0" * 33, "g" * 32, "0" * 32 + "\n" + "0" * 32):
        f.write_text(bad); assert "must hold one 128-bit key" in dies(c.read_troot_key, f), bad
    KEY = "3F9a1c77E0b24d58a6c1f0e93b7d2a64"
    f.write_text("  " + KEY + "\r\n"); assert c.read_troot_key(f) == KEY
    for bad in (b"\xff" * 32, KEY.encode("utf-16"), KEY.encode()[:16] + b"\x00" + KEY.encode()[17:],
                *(KEY.encode() + x for x in (b"\xa0", b"\x85", b"\x1c", b"\x1f"))):  # not ASCII whitespace
        f.write_bytes(bad); assert "must hold one 128-bit key" in dies(c.read_troot_key, f), bad
    f.write_bytes(b"\xef\xbb\xbf" + KEY.encode()); assert "starts with a byte-order mark" in dies(c.read_troot_key, f)
    f.write_text(KEY)
    if os.geteuid():  # root reads it anyway
        f.chmod(0); assert "cannot read" in dies(c.read_troot_key, f); f.chmod(0o600)
        k.chmod(0o600); assert "cannot read" in dies(c.read_troot_key, f); k.chmod(0o700)  # nor search its folder
    for bad in ("00" * 16, "FF" * 16, "5a" * 16, bytes(range(16)).hex(), bytes(range(16)).hex().upper(),
                bytes(range(15, -1, -1)).hex(), bytes(range(0, 32, 2)).hex(),
                bytes(x % 256 for x in range(248, 264)).hex(), "0001" * 8, "deadbeef" * 4, "0123456789abcdef" * 2,
                "0" * 31 + "1", "Ab12" * 8, b"0123456789abcdef".hex(), b"ABCDEF0123456789".hex()):
        f.write_text(bad); assert "is a guessable key" in dies(c.read_troot_key, f), bad
    for ok in ("00" * 12 + "01020304", KEY[:24] + KEY[:8], "deadbeef" * 2 + "0badf00d" * 2):  # 4+ bytes, no period 4/8
        f.write_text(ok); assert c.read_troot_key(f) == ok, ok
    real_sima = c.SIMA_TROOT_KEYS
    try:
        c.SIMA_TROOT_KEYS = {hashlib.sha256(bytes.fromhex(KEY)).hexdigest()}
        f.write_text(KEY.lower()); assert "is a SiMa.ai tRoot key published in dvboot" in dies(c.read_troot_key, f)
    finally:
        c.SIMA_TROOT_KEYS = real_sima
    assert len(c.SIMA_TROOT_KEYS) == 4 and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in c.SIMA_TROOT_KEYS)
    (k / "junk.pem").write_text("junk"); assert "is not a readable, unencrypted private key" in dies(c.rotpk, k / "junk.pem")
    subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-384", "-aes256",
                    "-pass", "pass:x", "-out", k / "enc.pem"], check=True, capture_output=True)
    assert "is not a readable, unencrypted private key" in dies(c.rotpk, k / "enc.pem")
    # the real public key with another private scalar: openssl takes the stored public key as it is
    sec1 = lambda pem: subprocess.run(["openssl", "ec", "-in", pem, "-outform", "DER"], capture_output=True, check=True).stdout  # noqa: E731
    subprocess.run(["openssl", "ecparam", "-name", "secp384r1", "-genkey", "-noout", "-out", k / "b.pem"], check=True)
    a, b = sec1(k / "rot-key.pem"), sec1(k / "b.pem"); i = a.index(b"\x04\x30") + 2
    (k / "forged.der").write_bytes(a[:i] + b[i:i + 48] + a[i + 48:])
    subprocess.run(["openssl", "pkey", "-inform", "DER", "-in", k / "forged.der", "-out", k / "forged.pem"], check=True)
    assert subprocess.run(["openssl", "pkey", "-in", k / "forged.pem", "-pubout", "-outform", "DER"],
                          capture_output=True).stdout == der, "same public key"
    assert "its public key does not match its private key" in dies(c.rotpk, k / "forged.pem")
    for alg in (["EC", "-pkeyopt", "ec_paramgen_curve:P-256"], ["EC", "-pkeyopt", "ec_paramgen_curve:P-521"],
                ["RSA", "-pkeyopt", "rsa_keygen_bits:2048"], ["ED25519"]):
        subprocess.run(["openssl", "genpkey", "-algorithm", *alg, "-out", k / "x.pem"], check=True, capture_output=True)
        assert "is not an ECDSA P-384 key" in dies(c.rotpk, k / "x.pem"), alg
# rekey_inputs / rekey_troot: a troot-<t>-pib deb with a stand-in aictool that records what it encrypts with
real_uname = os.uname  # re-keying needs x86-64 (aictool): run these as on one, whatever the runner
os.uname = lambda: argparse.Namespace(machine="x86_64")
with tempfile.TemporaryDirectory() as d:
    ws = Path(d); (ws / c.DEBS).mkdir(); (ws / "keys").mkdir(); (ws / "build").mkdir()
    assert "put a signed troot-modalix-pib in" in dies(c.rekey_inputs, ws, "modalix")
    OFF, BLOB, IVOFF, IV0 = 100, 0x1000, 164, b"\x11" * 8  # IV0: SiMa.ai's fixed IVa, copied into boot0
    BBR = lambda b: b"bbr-" + b.encode() + bytes(2100)  # noqa: E731  # past IMAGE_KEY_OFFSET 2048
    pkg = ws / "pkg"; share = pkg / "usr/share/troot-modalix-pib"; (pkg / "DEBIAN").mkdir(parents=True)
    (pkg / "DEBIAN/control").write_text("Package: troot-modalix-pib\nVersion: 1\nArchitecture: all\n"
                                        "Maintainer: t <t@t>\nDescription: t\n")
    share.mkdir(parents=True)
    (share / "layout.env").write_text(f"ROTPK_SLOT_OFFSET={OFF}\nROTPK_SLOT_SIZE=64\nIMAGE_KEY_OFFSET=2048\n"
                                      f"BOOT0_BLOB_OFFSET={BLOB}\nAPP_IV_OFFSET={IVOFF}\n"
                                      "BL1_OFFSET=20\nBL1_SIZE=30\nFIP_OFFSET=50\nFIP_SIZE=40\n")  # inside the \\xa5 prefix
    # stand-in aictool, as aictool: boot0 = IK|cfg||defines|plain depends on the image key alone; the
    # BBR = head(PKf, IVc)|cfg|IK|defines|plain, its first 16 bytes on the eFuse key and IV alone
    head = lambda pkf, iv: hashlib.sha256(f"{pkf}{iv}".encode()).hexdigest()[:16]  # noqa: E731
    real_aic = c.AICTOOL_SHA256; (ws / "bin").mkdir()
    (ws / "bin/aictool").write_text(
        "#!/usr/bin/python3\nimport hashlib, sys\na = sys.argv[1:]\nf = [open(a[i + 1]).read() for i, x in enumerate(a) if x == '-f']\n"
        "k = dict(ln.split(' = 0x') for ln in f[2].splitlines())\nassert 'licensekey = 0ab9z' in f[3], f[3]\n"
        "d = ','.join(a[i + 1] for i, x in enumerate(a) if x == '--define')\n"
        "iv = ''.join(x[6:] for x in d.split(',') if x.startswith('IVc=0x'))\n"
        "h = (hashlib.sha256((k['PKf'] + iv).encode()).hexdigest()[:16] + f'|{f[1]}|' + k['IK']\n"
        "     if f[1].endswith('_sw.cfg') else f'{k[\"IK\"]}|{f[1]}|')\n"
        "open(a[a.index('-o') + 1], 'wb').write(f'{h}|{d}|'.encode() + open(a[a.index('-s') + 1], 'rb').read())\n")
    c.AICTOOL_SHA256 = c.sha256(ws / "bin/aictool")  # the stand-in is the aictool pib re-keys with
    slot = b"RTPK\x01\x01\x20\x00" + bytes(56)
    for build in ("Debug", "Release"):
        (share / build).mkdir()
        (share / build / "boot0.bin").write_bytes(b"\xa5" * OFF + slot + IV0 + build.encode())
        (share / build / "bbr.bin").write_bytes(BBR(build))
    subprocess.run(["dpkg-deb", "--root-owner-group", "--build", pkg, ws / c.DEBS / "t.deb"],
                   check=True, capture_output=True)
    assert "keys/rot-key.pem not found (pib keys rot creates it)" in dies(c.rekey_inputs, ws, "modalix")
    with contextlib.redirect_stdout(io.StringIO()):
        c.cmd_keys_rot(argparse.Namespace(out=str(ws / "keys")))
    assert "troot-encryption.key not found" in dies(c.rekey_inputs, ws, "modalix")
    with contextlib.redirect_stdout(io.StringIO()):
        c.cmd_keys_troot(argparse.Namespace(out=str(ws / "keys")))
    assert "set PIB_AIC_LICENSE to the Modalix dss_semc_aic.lic that came with aictool, or build with --dev" in dies(c.rekey_inputs, ws, "modalix")
    os.environ["PIB_AIC_LICENSE"] = str(ws / "aic.lic")
    assert f"PIB_AIC_LICENSE {ws}/aic.lic not found" in dies(c.rekey_inputs, ws, "modalix")
    # aictool reads the licence after keys.cfg: a key or IV in it would replace the customer's
    for bad in ("licence", f"licensekey = 0ab\nIK = 0x{'1c' * 16}", "licensekey = 0ab; IVa = 0x1",
                "  PKf=0x1\n", "licensekey = 0ab\r\nIVc = 0x1\r\n", "LicenseKey = 0ab"):
        (ws / "aic.lic").write_text(bad)
        assert "must hold only comments and its licensekey line" in dies(c.rekey_inputs, ws, "modalix"), bad
    (ws / "aic.lic").write_bytes(b"#####\n# TIMESTAMP: x = y\n\n  licensekey = 0ab9z \r\n\n")
    assert "is not the aictool licence pib re-keys with" in dies(c.rekey_inputs, ws, "modalix")
    real_lic = c.AIC_LICENSE_SHA256; c.AIC_LICENSE_SHA256 = c.sha256(ws / "aic.lic")  # the stand-in is the licence
    assert "set PIB_AICTOOL to your aictool, or build with --dev" in dies(c.rekey_inputs, ws, "modalix")
    os.environ["PIB_AICTOOL"] = str(ws / "bin/none")
    assert f"PIB_AICTOOL {ws}/bin/none not found" in dies(c.rekey_inputs, ws, "modalix")
    os.environ["PIB_AICTOOL"] = str(ws / "aic.lic")
    assert "is not the aictool pib re-keys with" in dies(c.rekey_inputs, ws, "modalix")
    os.environ["PIB_AICTOOL"] = str(ws / "bin/aictool")
    # the user's cfgs, with SiMa.ai's key lines as dvboot has them: pib drops those, then checks the rest
    real_cfgs = c.AIC_CFGS; c.AIC_CFGS = {v: (n, hashlib.sha256(n.encode()).hexdigest()) for v, (n, _) in real_cfgs.items()}
    (ws / "cfg").mkdir()
    for v, (n, _) in c.AIC_CFGS.items():
        (ws / "cfg" / n).write_text(f"PKf = 0x{'5a' * 16}\n  IK=0x{'1c' * 16}\r\n{n}")
    assert "set PIB_AIC_HW_CFG to it, or build with --dev" in dies(c.rekey_inputs, ws, "modalix")
    os.environ["PIB_AIC_HW_CFG"] = str(ws / "cfg/none")
    assert f"PIB_AIC_HW_CFG {ws}/cfg/none not found" in dies(c.rekey_inputs, ws, "modalix")
    os.environ["PIB_AIC_HW_CFG"] = str(ws / "cfg/dss_semc_aic_sw.cfg")
    assert "is not the dss_semc_aic_hw.cfg pib re-keys with" in dies(c.rekey_inputs, ws, "modalix")
    for v, (n, _) in c.AIC_CFGS.items():
        os.environ[v] = str(ws / "cfg" / n)
    other = ws / "other"; (other / "DEBIAN").mkdir(parents=True)  # sorts first, another package
    (other / "DEBIAN/control").write_text((pkg / "DEBIAN/control").read_text().replace("-pib", "-secure"))
    subprocess.run(["dpkg-deb", "--root-owner-group", "--build", other, ws / c.DEBS / "a.deb"], check=True, capture_output=True)
    deb, anchor, pkf, ik, lic, tool, cfgs = c.rekey_inputs(ws, "modalix")
    assert cfgs == {n: n.encode() for n, _ in c.AIC_CFGS.values()}, "the key lines dropped, the rest as given"
    assert lic == (ws / "aic.lic").read_bytes() and deb.name == "t.deb" and anchor == c.rotpk(ws / "keys/rot-key.pem")
    assert tool == (ws / "bin/aictool").read_bytes()
    (ws / "keys/troot-image.key").write_text(pkf.upper() + "\n")
    assert "are the same key" in dies(c.rekey_inputs, ws, "modalix")
    (ws / "keys/troot-image.key").write_text(ik + "\n")
    root = ws / "root"; boot = root / "boot"
    for x in ("Debug", "Release", "secure", "../var/lib/dpkg"):
        (boot / x).mkdir(parents=True)
    # the image's ATF (the customer's): check_fip_chain is stubbed, its own tests cover the real one
    BL1, FIP = b"bl1" * 3, b"customer-fip"
    (boot / "bl1.bin").write_bytes(BL1); (boot / "fip.bin").write_bytes(FIP)
    real_chain = c.check_fip_chain
    def chain(want):  # check_fip_chain passes only want, signed with keys/rot-key.pem's anchor
        c.check_fip_chain = lambda f, a: None if (f, a) == (want, anchor) else c.die("/boot/fip.bin: not the customer's")
    chain(FIP)
    status = root / "var/lib/dpkg/status"
    vouch = root / "usr/share/troot-modalix-secure/troot-modalix-pib.sha256"; vouch.parent.mkdir(parents=True)
    def sign_pib():  # what troot-<t>-secure ships: sha256sum over the pib payload
        vouch.write_text("".join(f"{c.sha256(p)}  {p.relative_to(pkg)}\n" for p in sorted(share.rglob("*")) if p.is_file()))
    sign_pib()
    # what troot-modalix-secure installs: SiMa.ai's keys, the cfgs' own IVs, SiMa.ai's ROTPK in the slot
    SIMA_PKF, SIMA_IK, SIMA_ROT = "5a17c3e90b6d42f8a1e57c3d906b28f4", "1c29e8b3f05a7d64c12e9b38f7a4065d", "e7" * 32
    sima_hash = boot / "secure/rotpk.hash"; sima_hash.write_text(SIMA_ROT + "\n")
    b0 = f"{SIMA_IK}|dss_semc_aic_sw_app_0.cfg|||".encode() + b"\xa5" * OFF + slot[:8] + bytes.fromhex(SIMA_ROT) + \
        bytes(24) + IV0 + b"Release"
    (boot / "Release/boot0.be").write_bytes(b0)
    (boot / "Release/troot_blob.be").write_bytes(
        f"{head(SIMA_PKF, '')}|dss_semc_aic_sw.cfg|{SIMA_IK}|Koff=2048|".encode().ljust(BLOB, b"\0") + b0)
    snap = lambda: {p: p.read_bytes() for p in sorted(boot.rglob("*")) if p.is_file()}  # noqa: E731
    done = snap()
    def rekey():  # re-key, then put SiMa.ai's rotpk.hash back: the next run starts from troot-<t>-secure
        with contextlib.redirect_stdout(io.StringIO()):
            c.rekey_troot(root, ws, "modalix")
        assert sima_hash.read_text() == anchor + "\n"; sima_hash.write_text(SIMA_ROT + "\n")
    def dies_alone(want):
        assert want in dies(c.rekey_troot, root, ws, "modalix"), want
        assert snap() == done, f"{want}: the image is as it was"
    sec = lambda v: f"Package: troot-modalix-secure\nStatus: install ok installed\nVersion: {v}\n"  # noqa: E731
    # check_debs runs again at finish time (custom-debs/ may have changed); stubbed: no signing key here
    verified, real_cd = [], (c.check_debs, c.load_config)
    c.load_config = lambda w: {"ws": w}
    c.check_debs = lambda w, cfg: c.die("t.deb is not signed")
    dies_alone("pib: t.deb is not signed")
    c.check_debs = lambda w, cfg: verified.append(cfg)
    status.write_text("")
    assert "but the image installs troot-modalix-secure None" in dies(c.rekey_troot, root, ws, "modalix")
    status.write_text(sec("2"))
    dies_alone("t.deb is version 1, but the image installs troot-modalix-secure 2")
    status.write_text(sec("1"))
    # SiMa.ai's image key, eFuse key or both, in either role: refused, whichever the other key is
    mine = {k: (ws / "keys" / k).read_text() for k in c.TROOT_KEYS}
    for efuse, image, want in ((pkf, SIMA_IK, "keys/troot-image.key is SiMa.ai's image key"),
                               (SIMA_PKF, ik, "keys/troot-encryption.key is SiMa.ai's eFuse key"),
                               (SIMA_PKF, SIMA_IK, "keys/troot-image.key is SiMa.ai's image key"),
                               (SIMA_IK, ik, "keys/troot-encryption.key is SiMa.ai's image key"),
                               (pkf, SIMA_PKF, "keys/troot-image.key is SiMa.ai's eFuse key"),
                               (SIMA_IK, SIMA_PKF, "keys/troot-encryption.key is SiMa.ai's image key")):
        for k, v in zip(c.TROOT_KEYS, (efuse, image)): (ws / "keys" / k).write_text(v + "\n")
        dies_alone(want)
    for k, v in mine.items(): (ws / "keys" / k).write_text(v)
    (ws / "tmp").mkdir(); tempfile.tempdir = str(ws / "tmp")  # where rekey_troot's scratch (keys.cfg) goes
    # the licence changed after its check: aictool still reads the bytes checked
    c.check_debs = lambda w, cfg: (verified.append(cfg), (ws / "aic.lic").write_text(f"IK = 0x{'0f' * 16}\n"))
    rekey()
    (ws / "aic.lic").write_bytes(lic); c.check_debs = lambda w, cfg: verified.append(cfg)
    tempfile.tempdir = None
    assert verified and verified[-1] == {"ws": ws}, "the workspace's own config"
    def ivs():  # every IV the image holds: boot0's IVa and the BBR's IVc, per build
        blobs = [(boot / b / "troot_blob.be").read_bytes() for b in ("Debug", "Release")]
        return [tuple(re.search(rb"IV%s=0x([0-9a-f]{16})" % v, x)[1] for v in (b"a", b"c")) for x in blobs]
    for build, (iva, ivc) in zip(("Debug", "Release"), ivs()):
        plain = b"\xa5" * 20 + BL1.ljust(30, b"\0") + FIP.ljust(40, b"\0") + b"\xa5" * 10 + slot[:8] + \
            bytes.fromhex(anchor) + bytes(24) + bytes.fromhex(iva.decode()) + build.encode()
        b0 = (boot / build / "boot0.be").read_bytes()
        assert b0 == f"{ik}|dss_semc_aic_sw_app_0.cfg||IVa=0x{iva.decode()}|".encode() + plain, build
        bbr = f"{head(pkf, ivc.decode())}|dss_semc_aic_sw.cfg|{ik}|IVc=0x{ivc.decode()},Koff=2048|".encode() + BBR(build)
        assert (boot / build / "troot_blob.be").read_bytes() == bbr.ljust(BLOB, b"\0") + b0, build
    first = ivs()
    rekey()
    every = sum(first + ivs(), ())
    assert len(every) == 8 == len(set(every)), "a fresh IV for each of the 8 encryptions: no nonce is reused"
    assert json.loads((ws / "build/rekey.json").read_text()) == {"deb": "t.deb", "deb_sha256": c.sha256(deb),
        "boot0_sha256": c.sha256(boot / "Release/boot0.be")}, "what write_manifest checks out/ against"
    assert not list((ws / "tmp").iterdir()), "no scratch, and so no keys.cfg, left behind"
    real = os.uname
    try:
        os.uname = lambda: argparse.Namespace(machine="aarch64")
        assert "needs an x86-64 host (aictool is an x86 program)" in dies(c.rekey_inputs, ws, "modalix")
    finally:
        os.uname = real
    # refusals replace nothing: no ROTPK slot or one past the end, SiMa's ROT key, bad layout.env, ...
    done = snap()
    def rebuild(build, name, data, vouched=True):
        (share / build / name).write_bytes(data)
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", pkg, ws / c.DEBS / "t.deb"],
                       check=True, capture_output=True)
        if vouched: sign_pib()
    # provenance: the payload must be exactly what troot-modalix-secure's troot-modalix-pib.sha256 lists
    listed = vouch.read_text()
    vouch.unlink(); dies_alone("troot-modalix-secure 1 has no troot-modalix-pib.sha256 to check t.deb against")
    for bad in (listed + f"{'0' * 64}  usr/share/troot-modalix-pib/gone\n",   # a file the deb lacks
                "".join(listed.splitlines(True)[1:]),                            # a file it does not list
                listed.replace(c.sha256(share / "Release/bbr.bin"), "0" * 64)):  # a changed file
        vouch.write_text(bad); dies_alone("t.deb does not match the troot-modalix-pib.sha256 of troot-modalix-secure 1")
    vouch.write_text(listed)
    rebuild("Release", "bbr.bin", BBR("Release") + b"x", vouched=False)
    dies_alone("t.deb does not match the troot-modalix-pib.sha256 of troot-modalix-secure 1")
    rebuild("Release", "bbr.bin", BBR("Release"))
    (share / "Release/link").symlink_to("../layout.env"); rebuild("Release", "x", b"x")
    dies_alone("t.deb holds a symbolic link")
    (share / "Release/link").unlink(); (share / "Release/x").unlink(); rebuild(".", "layout.env", (share / "layout.env").read_bytes())
    # a hard link from where pib writes its scratch (boot0.bin) to a vouched input changes nothing
    os.link(share / "Release/bbr.bin", pkg / "boot0.bin"); rebuild(".", "layout.env", (share / "layout.env").read_bytes())
    rekey()
    assert (boot / "Release/troot_blob.be").read_bytes().split(b",Koff=2048|")[1].startswith(BBR("Release"))
    (pkg / "boot0.bin").unlink(); rebuild(".", "layout.env", (share / "layout.env").read_bytes()); done = snap()
    # Release refused after Debug passed: Debug is not replaced on its own
    rebuild("Release", "boot0.bin", b"\xa5" * 200)
    dies_alone(f"t.deb: no ROTPK slot at {OFF} in Release/boot0.bin")
    rebuild("Release", "boot0.bin", b"\xa5" * OFF + slot + IV0 + b"Release")
    for v in (b"\x02\x01", b"\x01\x02"):  # a slot version other than 1.1
        rebuild("Debug", "boot0.bin", b"\xa5" * OFF + b"RTPK" + v + slot[6:])
        dies_alone(f"t.deb: no ROTPK slot at {OFF} in Debug/boot0.bin")
    for bad in (b"\xa5" * 200, b"\xa5" * OFF + slot[:39]):
        rebuild("Debug", "boot0.bin", bad)
        assert f"t.deb: no ROTPK slot at {OFF} in Debug/boot0.bin" in dies(c.rekey_troot, root, ws, "modalix")
    rebuild("Debug", "boot0.bin", b"\xa5" * OFF + slot + IV0)
    # SiMa.ai's ROT key: the one troot-modalix-secure's rotpk.hash names, the slot being zeroed
    sima_hash.write_text(anchor.upper() + "\n"); done = snap(); dies_alone("keys/rot-key.pem is SiMa.ai's ROT key")
    for bad in ("", "zz" * 32, "e7" * 31, "e7" * 33):
        sima_hash.write_text(bad); done = snap()
        dies_alone("troot-modalix-secure 1: missing or malformed /boot/secure/rotpk.hash")
    sima_hash.unlink(); done = snap(); dies_alone("troot-modalix-secure 1: missing or malformed /boot/secure/rotpk.hash")
    sima_hash.write_text(SIMA_ROT + "\n"); done = snap()
    layout = (share / "layout.env").read_text()
    rebuild(".", "layout.env", layout.replace(f"ROTPK_SLOT_OFFSET={OFF}", "ROTPK_SLOT_OFFSET=-64").encode())
    assert "no ROTPK slot at -64 in Debug/boot0.bin" in dies(c.rekey_troot, root, ws, "modalix"), "a negative offset onto a slot"
    for bad in (layout.replace("IMAGE_KEY_OFFSET=2048", "IMAGE_KEY_OFFSET=x"),
                layout.replace("BOOT0_BLOB_OFFSET", "OTHER"), layout.replace("APP_IV_OFFSET", "OTHER"), layout + "junk\n"):
        rebuild(".", "layout.env", bad.encode())
        assert "t.deb: missing or malformed layout.env" in dies(c.rekey_troot, root, ws, "modalix"), bad
    # IMAGE_KEY_OFFSET: a 16-byte key inside the smaller bbr.bin (Debug, 2109 bytes)
    for koff, ok in ((-1, False), (15, False), (2093, True), (2094, False)):
        rebuild(".", "layout.env", layout.replace("IMAGE_KEY_OFFSET=2048", f"IMAGE_KEY_OFFSET={koff}").encode())
        if ok:
            rekey()
            assert b",Koff=2093|" in (boot / "Debug/troot_blob.be").read_bytes(); done = snap()
        else:
            dies_alone(f"t.deb: IMAGE_KEY_OFFSET {koff} is outside Debug/bbr.bin")
    # BOOT0_BLOB_OFFSET: from the encrypted BBR's size (the larger, Release) up to 1 MiB
    enc = len(f"{'0' * 16}|dss_semc_aic_sw.cfg|{ik}|IVc=0x{'0' * 16},Koff=2048|".encode() + BBR("Release"))
    for blob, ok in ((enc, True), (enc - 1, False), (1 << 20, True), ((1 << 20) + 1, False)):
        rebuild(".", "layout.env", layout.replace(f"BOOT0_BLOB_OFFSET={BLOB}", f"BOOT0_BLOB_OFFSET={blob}").encode())
        if ok:
            rekey()
            assert len((boot / "Debug/troot_blob.be").read_bytes()) == blob + len((boot / "Debug/boot0.be").read_bytes())
            done = snap()
        else:
            dies_alone(f"t.deb: BOOT0_BLOB_OFFSET {blob} is not between the encrypted BBR's size")
    # APP_IV_OFFSET: 8 bytes inside the smaller boot0.bin (Debug, 172 bytes); 0x-hex still parses
    for ivo, ok in ((-1, False), (165, False), (hex(IVOFF), True), (164, True)):
        rebuild(".", "layout.env", layout.replace(f"APP_IV_OFFSET={IVOFF}", f"APP_IV_OFFSET={ivo}").encode())
        if ok:
            rekey(); done = snap()
        else:
            dies_alone(f"t.deb: APP_IV_OFFSET {ivo} is outside Debug/boot0.bin")
    rebuild(".", "layout.env", layout.encode())
    # BL1/FIP: the image's own, signed with keys/rot-key.pem, each within its boot0 region
    def atf(bl1, fip, want=None):
        global done
        for n, v in (("bl1.bin", bl1), ("fip.bin", fip)):
            if v is None: (boot / n).unlink(missing_ok=True)
            else: (boot / n).write_bytes(v)
        done = snap()
        if want: dies_alone(want)
        else: rekey(); done = snap()
    atf(None, FIP, "the image lacks /boot/bl1.bin or /boot/fip.bin")
    atf(BL1, None, "the image lacks /boot/bl1.bin or /boot/fip.bin")
    atf(BL1, b"sima-fip", "/boot/fip.bin: not the customer's")
    atf(b"x" * 31, FIP, "/boot/bl1.bin is 31 bytes, more than the 30 boot0 holds")
    atf(b"x" * 30, FIP)
    assert (boot / "Debug/boot0.be").read_bytes().split(b"|", 4)[-1][20:50] == b"x" * 30, "a full BL1 region"
    c.check_fip_chain = lambda f, a: None  # noqa: E731
    atf(BL1, b"f" * 41, "/boot/fip.bin is 41 bytes, more than the 40 boot0 holds")
    atf(BL1, b"f" * 40)
    atf(BL1, b"", "/boot/bl1.bin or /boot/fip.bin is empty")
    atf(b"", FIP, "/boot/bl1.bin or /boot/fip.bin is empty")
    chain(FIP)
    atf(BL1, FIP)
    for bad in (layout.replace("BL1_SIZE", "OTHER"), layout.replace("FIP_OFFSET=50", "FIP_OFFSET=x")):
        rebuild(".", "layout.env", bad.encode())
        assert "t.deb: missing or malformed layout.env" in dies(c.rekey_troot, root, ws, "modalix"), bad
    # Debug/boot0.bin is 172 bytes here: a region must fit in it
    for bad, want, region in (("FIP_SIZE=40", "FIP_SIZE=200", "FIP region 50+200"), ("BL1_OFFSET=20", "BL1_OFFSET=-1", "BL1 region -1+30"),
                              ("FIP_OFFSET=50", "FIP_OFFSET=133", "FIP region 133+40")):
        rebuild(".", "layout.env", layout.replace(bad, want).encode())
        dies_alone(f"t.deb: the {region} is outside Debug/boot0.bin")
    rebuild(".", "layout.env", layout.replace("FIP_OFFSET=50", "FIP_OFFSET=132").encode()); rekey(); done = snap()
    rebuild(".", "layout.env", layout.encode())
    c.check_fip_chain = real_chain
    c.AICTOOL_SHA256, c.AIC_CFGS, c.AIC_LICENSE_SHA256 = real_aic, real_cfgs, real_lic
    c.check_debs, c.load_config = real_cd
    for v in ("PIB_AIC_LICENSE", "PIB_AICTOOL", *c.AIC_CFGS):
        os.environ.pop(v)
os.uname = real_uname
# write_manifest(): a re-keyed securepalette boot0 is not compared with SiMa's release
with tempfile.TemporaryDirectory() as t:
    ws = Path(t); out = ws / "out"; out.mkdir(); (ws / "build").mkdir()
    stem = "elxr-securepalette-modalix-3.0.0.1-"
    (out / (stem + "agate-arm64-boot0.be")).write_bytes(b"mine")
    (ws / "build/packages.json").write_text(json.dumps([{"name": "troot-modalix-secure", "version": "3", "origin": "sima"}]))
    real = c.release_boot0_md5
    c.release_boot0_md5 = lambda spec, cfg: hashlib.md5(b"sima").hexdigest()
    cfg = {"release": "3.0.0", "base": "securepalette", "target": "modalix"}
    rekey = ws / "build/rekey.json"
    try:
        for got in (None, hashlib.sha256(b"other").hexdigest()):  # no re-key record, or one of another boot0.be
            if got: rekey.write_text(json.dumps({"deb": "t.deb", "deb_sha256": "d", "boot0_sha256": got}))
            assert "boot0.be is not the one pib build re-keyed" in dies(c.write_manifest, ws, out, cfg, "3.0.0.1", stem, "S")
            assert not list(out.glob("*.manifest.json"))
        rekey.write_text(json.dumps({"deb": "t.deb", "deb_sha256": "d", "boot0_sha256": hashlib.sha256(b"mine").hexdigest()}))
        c.write_manifest(ws, out, cfg, "3.0.0.1", stem, "S")
        assert json.loads((out / (stem + "agate-arm64.manifest.json")).read_text())["boot0"] == \
            {"source": "re-keyed", "package": "t.deb", "package_sha256": "d", "sha256": hashlib.sha256(b"mine").hexdigest()}
        assert "md5 check failed for boot0.be" in dies(c.write_manifest, ws, out, cfg, "3.0.0.1+dev", stem, "S"), \
            "--dev keeps SiMa's tRoot, checked"
    finally:
        c.release_boot0_md5 = real
# release_boot0_md5: only the line sima_release_line() gives, the version asked for, the md5 from the package's md5sums
calls, lists = [], []
def fake_run(cmd, cwd=None, **k):
    calls.append(cmd)
    if cmd[0] == "apt-get" and cmd[-1] == "update":
        lists.append(Path(next(o for o in cmd if o.startswith("-oDir::Etc::sourcelist=")).partition("=")[2]).read_text())
    if cmd[0] == "apt-get" and cmd[-2] == "download":
        (Path(cwd) / "troot-modalix_3.0.0_arm64.deb").write_text("deb")
    if cmd[0] == "dpkg-deb":
        return MD5SUMS
    return ""
real = c.run
assert dies(c.release_boot0_md5, "troot-modalix", {}) == "pib: PIB_SIMA_APT_URL or /etc/pib-codename is missing; run inside the PIB container"
os.environ.update(PIB_SIMA_APT_URL="https://r.example/rel", PIB_CODENAME="agate")
try:
    c.run = fake_run
    MD5SUMS = "aa  boot/Release/boot0.bex\nbb  boot/Release/boot0.be\ncc  boot/other\n"
    assert c.release_boot0_md5("troot-modalix=3.0.0", {}) == "bb"
    assert calls[1][-2:] == ["download", "troot-modalix=3.0.0"] and "-oDir::Etc::sourceparts=/dev/null" in calls[0], calls
    assert lists == ["deb [signed-by=/usr/share/keyrings/simaai-public.gpg] https://r.example/rel agate non-free\n"], lists
    assert c.release_boot0_md5("troot-modalix", {"sima_source": "deb http://m.example/sima agate non-free"}) == "bb"
    assert lists[1] == "deb http://m.example/sima agate non-free\n", lists
    MD5SUMS = "aa  boot/other\n"
    assert dies(c.release_boot0_md5, "troot-modalix", {}) == "pib: troot-modalix md5sums has no boot/Release/boot0.be"
finally:
    c.run = real
    os.environ.pop("PIB_SIMA_APT_URL"); os.environ.pop("PIB_CODENAME")
# cmd_build: a boot0.be check that fails, or cannot run, leaves no out/<stem>* behind
with tempfile.TemporaryDirectory() as t:
    ws = Path(t); here = os.getcwd(); os.chdir(ws)
    out = ws / "out"; (ws / "build").mkdir(); (ws / "configs/images").mkdir(parents=True)
    cfg = {"base": "minimal", "target": "modalix", "version": "3.0.0.1", "release": "3.0.0"}
    stubs = dict(load_config=lambda ws: cfg, check_credentials=lambda: None, check_debs=lambda ws, cfg, dev: c.die("dev reaches check_debs") if dev else [],
                 check_repo=lambda debs: None, build_signing=lambda ws, cfg, dev: ("k", "c", "ca"),
                 write_effective=lambda *a: ws / "configs/images/pib.yaml")
    saved = {k: getattr(c, k) for k in (*stubs, "release_boot0_md5")}
    real_sp = c.subprocess.run
    def fake_rs(cmd, *a, **k):
        if cmd[:2] != ["rs", "build"]:
            return real_sp(cmd, *a, **k)
        for n in ("agate-arm64-boot0.be", "agate-arm64.unsigned.swu", "agate-arm64.img.gz"):
            (out / ("elxr-minimal-modalix-3.0.0.1-" + n)).write_text("b0")
        (ws / "build/packages.json").write_text(json.dumps([{"name": "troot-modalix", "version": "3", "origin": "sima"}]))
        return subprocess.CompletedProcess(cmd, 0)
    (ws / "out").mkdir(); (out / "elxr-palette-modalix-3.0.0.1-agate-arm64.swu").write_text("other image")
    os.environ.update(PIB_SIMA_APT_URL="https://r.example/rel", PIB_CODENAME="agate")
    try:
        for k, v in stubs.items(): setattr(c, k, v)
        (ws / ".gitignore").write_text("mine\n")
        assert dies(c.cmd_build, argparse.Namespace(supplier=" ", dev=False)).startswith("pib: --supplier")
        assert (ws / ".gitignore").read_text() == "mine\n", "a refused command line changes nothing"
        assert dies(c.cmd_build, argparse.Namespace(supplier=None, dev=True)) == "pib: dev reaches check_debs"
        c.subprocess.run = fake_rs
        def stop(spec, cfg): next(iter(()))   # StopIteration, as when apt-get download leaves no .deb
        for md5, want in ((lambda spec, cfg: "0" * 32, "md5 check failed for boot0.be"),
                          (lambda spec, cfg: c.die("no SiMa release apt line"), "no SiMa release apt line"), (stop, None)):
            c.release_boot0_md5 = md5
            if want:
                assert want in dies(c.cmd_build, argparse.Namespace(supplier=None, dev=False)), want
            else:
                try:
                    c.cmd_build(argparse.Namespace(supplier=None, dev=False)); raise AssertionError("did not fail")
                except StopIteration:
                    pass
            assert sorted(p.name for p in out.iterdir()) == ["elxr-palette-modalix-3.0.0.1-agate-arm64.swu"], list(out.iterdir())
        # success: manifest written, the throwaway signature dropped, SHA256SUMS over out/
        def fake_ok(cmd, *a, **k):
            if cmd[:2] != ["rs", "build"]:
                return real_sp(cmd, *a, **k)
            assert k["env"]["MIRROR_1"] == want_m1, k["env"].get("MIRROR_1")
            assert not (ws / "build/rekey.json").exists(), "an earlier build's re-key record is gone"
            b = ws / "b"; b.mkdir(exist_ok=True)
            for n in ("sw-description", "sw-description.sig", "boot0.be"): (b / n).write_text(n)
            c.write_swu(["sw-description", "sw-description.sig", "boot0.be"], b, out / "elxr-minimal-modalix-3.0.0.1-agate-arm64.swu")
            (out / "elxr-minimal-modalix-3.0.0.1-agate-arm64-boot0.be").write_text("b0")
            return subprocess.CompletedProcess(cmd, 0)
        c.subprocess.run = fake_ok
        (ws / "build/rekey.json").write_text("{}")
        want_m1 = "deb [signed-by=/usr/share/keyrings/simaai-public.gpg] https://r.example/rel agate non-free"
        c.release_boot0_md5 = lambda spec, cfg: hashlib.md5(b"b0").hexdigest()
        with contextlib.redirect_stdout(io.StringIO()) as o:
            c.cmd_build(argparse.Namespace(supplier=None, dev=False))
        assert (ws / ".gitignore").read_text() == "mine\n" + c.GITIGNORE.split("\n", 1)[1], "pib build adds what is missing"
        S = "elxr-minimal-modalix-3.0.0.1-agate-arm64"
        assert sorted(p.name for p in out.iterdir()) == sorted(["SHA256SUMS", S + "-boot0.be", S + ".manifest.json", S + ".unsigned.swu",
                                                                "elxr-palette-modalix-3.0.0.1-agate-arm64.swu"]), list(out.iterdir())
        with tempfile.TemporaryDirectory() as x:
            assert c.read_swu(out / (S + ".unsigned.swu"), x) == ["sw-description", "boot0.be"]
        m = json.loads((out / (S + ".manifest.json")).read_text())
        assert m["version"] == "3.0.0.1" and m["supplier"] == "SiMa.ai" and m["boot0"]["sha256"] == c.sha256(out / (S + "-boot0.be"))
        assert len((out / "SHA256SUMS").read_text().splitlines()) == 4 and o.getvalue().endswith(f"pib: artifacts in {out}\n")
        # sima_source: rs installs from it and the boot0.be check reads the same line
        cfg["sima_source"] = want_m1 = "deb [signed-by=/usr/share/keyrings/simaai-public.gpg] http://m.example/sima agate non-free"
        checked = []
        c.release_boot0_md5 = lambda spec, cfg: checked.append(c.sima_release_line(cfg)) or hashlib.md5(b"b0").hexdigest()
        with contextlib.redirect_stdout(io.StringIO()):
            c.cmd_build(argparse.Namespace(supplier=None, dev=False))
        assert checked == [want_m1], checked
    finally:
        c.subprocess.run = real_sp
        for k, v in saved.items(): setattr(c, k, v)
        os.environ.pop("PIB_SIMA_APT_URL"); os.environ.pop("PIB_CODENAME")
        os.chdir(here)
# sign-debs: every custom-debs/*.deb, nothing else, re-signs in place
with tempfile.TemporaryDirectory() as d:
    t = Path(d); here = os.getcwd(); os.chdir(t)
    try:
        (t / "keys").mkdir(); c.gen_deb_key(t / "keys"); pub, key = t / "keys/debs-signing.asc", "keys/debs-signing.secret.asc"
        sign = lambda k=key: c.cmd_sign_debs(argparse.Namespace(key=k))
        assert "no .debs in custom-debs/" in dies(sign), "no folder"
        (t / c.DEBS).mkdir(); assert "no .debs in custom-debs/" in dies(sign), "empty folder"
        a, b = t / c.DEBS / "a_1_arm64.deb", t / c.DEBS / "b_1_all.deb"
        a.write_bytes(b"a"); (t / c.DEBS / "notes.txt").write_text("x")
        sign(); c.check_deb_signature([a], pub)   # one deb
        b.write_bytes(b"b"); out = io.StringIO()
        with contextlib.redirect_stdout(out): sign()
        c.check_deb_signature([a, b], pub)
        assert out.getvalue() == "pib: wrote custom-debs/a_1_arm64.deb.sig\npib: wrote custom-debs/b_1_all.deb.sig\n", out.getvalue()
        assert not (t / c.DEBS / "notes.txt.sig").exists()
        b.write_bytes(b"b2"); assert "not signed by the customer key" in dies(c.check_deb_signature, [b], pub)
        sign(); c.check_deb_signature([a, b], pub)   # existing .sig overwritten
        b.with_name(b.name + ".sig").unlink()
        assert "gpg failed" in dies(sign, "keys/missing.asc"); assert not b.with_name(b.name + ".sig").exists(), "bad key"
    finally:
        os.chdir(here)
assert c.parser().parse_args(["sign-debs"]).fn is c.cmd_sign_debs
assert dies(c.parser().parse_args, ["sign-deb", "x.deb"]) == "2", "old name gone"
# --help lists the public commands only
h = c.parser().format_help()
assert "_finish" not in h and "SUPPRESS" not in h and "verify-debs" in h, h
# licence heuristic: whole words only, LGPL is not GPL
import importlib.util
spec = importlib.util.spec_from_file_location("xl", ROOT / "scripts/extract_licenses.py")
xl = importlib.util.module_from_spec(spec); spec.loader.exec_module(xl)
with tempfile.TemporaryDirectory() as d:
    def lic(text):
        Path(d, "copyright").write_text(text)
        return xl.extract_licenses(str(Path(d, "copyright")))
    assert lic("misc files, see disc") is None, "misc is not ISC"
    assert lic("Under the LGPL v2 or later") == {"LGPL-2+"}, lic("Under the LGPL v2 or later")
    assert lic("LGPL version 2") == {"LGPL-2"} and lic("LGPL version 3") == {"LGPL-3"}
    assert lic("GPL v2 or later") == {"GPL-2+"} and lic("GPL version 3") == {"GPL-3"}
    assert lic("ISC License") == {"ISC"} and lic("") is None
    assert lic("License: MIT\nsome GPL v2 text") == {"MIT"}, "DEP-5 wins over the heuristic"
    assert xl.extract_licenses(str(Path(d, "missing"))) is None
# a missing input file ends in one pib: line, not a traceback
with tempfile.TemporaryDirectory() as d:
    for argv in (["verify", "--ca", f"{d}/ca.crt", f"{d}/no.swu"], ["diff", "--against", f"{d}/no.json", "--image", f"{d}/no.cdx.json"]):
        try:
            c.main(argv)
            raise AssertionError(argv)
        except SystemExit as e:
            assert str(e.code).startswith("pib: ") and "No such file or directory" in str(e.code), e.code
# pib sign with no SWU: the image.yaml version's bundle, not whatever else out/ still holds
import argparse, contextlib, io
with tempfile.TemporaryDirectory() as t:
    here = os.getcwd(); os.chdir(t); (Path(t) / "out").mkdir()
    real_rs, real_gk = c.read_swu, c.gen_keys
    picked = []
    def pick(swu, d): picked.append(str(swu)); raise StopIteration
    def sign(ver):
        y = Path("image.yaml")
        y.unlink(missing_ok=True)
        if ver: y.write_text(f"base: minimal\ntarget: modalix\nversion: {ver}\n")
        with contextlib.redirect_stderr(io.StringIO()):
            try: c.cmd_sign(argparse.Namespace(swu=None, out=None, dev=True, key=None, cert=None, pkcs11=None, encrypt=False, aes_key=None))
            except StopIteration: return picked.pop()
            except SystemExit as e: return str(e.code)
    N = "out/elxr-minimal-modalix-{}-agate-arm64.{}swu"
    for v, k in (("3.0.0.1", "unsigned."), ("3.0.0.1", ""), ("3.0.0.10", "unsigned."), ("3.0.0.2", "unsigned.")):
        Path(N.format(v, k)).write_text("x")
    try:
        c.read_swu, c.gen_keys = pick, lambda *a, **k: None
        assert sign("3.0.0.2") == N.format("3.0.0.2", "unsigned.")
        assert sign("3.0.0.1") == N.format("3.0.0.1", "unsigned."), "not 3.0.0.10, not the signed one"
        assert sign(None) == "pib: name the .swu to sign (out/ holds 3)", "no image.yaml: every unsigned bundle"
        assert sign("3.0.0.3") == "pib: name the .swu to sign (out/ holds 0)"
        Path(N.format("3.0.0.1", "unsigned.")).unlink()
        assert sign("3.0.0.1") == N.format("3.0.0.1", ""), "only the signed one left: re-sign it"
    finally:
        c.read_swu, c.gen_keys = real_rs, real_gk; os.chdir(here)
# simaai-growlvm: no LV behind / (netboot, cpio) exits 0; growpart 1 is NOCHANGE, 2 a failure
gl = (ROOT / "configs/images/overlay/simaai/usr/sbin/simaai-growlvm").read_text()
pre = gl[:gl.index("# Discover the volume group")].replace("/proc/cmdline", "/dev/null")
for src_ in ("10.0.0.1:/nfs", "rootfs", ""):
    r = subprocess.run(["bash", "-c", f'findmnt() {{ echo "{src_}"; }}\n' + pre + "echo past"], capture_output=True, text=True)
    assert r.returncode == 0 and "not on a logical volume" in r.stdout and "past" not in r.stdout, (src_, r)
gp = gl[gl.index("rc=0\ngrowpart"):gl.index("# Let LVM see")]
for rc_, out_ in ((0, "grew /dev/d partition 1"), (1, "already spans"), (2, "failed (exit 2)")):
    r = subprocess.run(["bash", "-c", gl[gl.index("set -eu"):gl.index("# The rootfs A/B")] + f"growpart() {{ return {rc_}; }}\npartprobe() {{ :; }}\nDISK=d PART_NUM=1\n" + gp + "echo past"],
                       capture_output=True, text=True)
    assert out_ in r.stdout + r.stderr and (r.returncode == 0) == (rc_ < 2) and ("past" in r.stdout) == (rc_ < 2), (rc_, r)
if "FIT_SKIPPED" in globals():
    sys.exit("the FIT asserts did not run: mkimage, dtc or openssl missing; the other asserts passed")
print("ALL CLI ASSERTS PASSED")
