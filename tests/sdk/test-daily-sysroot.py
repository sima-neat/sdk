#!/usr/bin/env python3
"""Test daily package selection using Debian's actual version comparisons."""
import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('sdk_setup', ROOT / 'scripts/simaai_setup_sdk.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
PLATFORM = '3.0.0~git202609090513.9e68a68-1218'


def candidate(version, site='debian.neat.sima.ai', codename='agate'):
    return SimpleNamespace(version=version, origins=[SimpleNamespace(site=site, codename=codename)])


class DailySelectionTest(unittest.TestCase):
    def test_independent_component_version_and_build_cutoff(self):
        future = candidate('2.2.0~git202609100513.abcdef0-1220')
        selected = candidate('2.2.0~git202609090513.abcdef0-1218')
        older = candidate('2.2.0~git202609080513.abcdef0-1211')
        self.assertIs(module.daily_candidate([future, selected, older], PLATFORM), selected)
        self.assertIs(module.daily_candidate([future, older], PLATFORM), older)
        self.assertIsNone(module.daily_candidate([future], PLATFORM))

    def test_master_cohort_does_not_select_develop_or_future_packages(self):
        daily = candidate('2.2.0~git202610190000.abcdef0-2254')
        future = candidate('2.2.0~pre2263')
        selected = candidate('2.2.0~pre2254')
        older = candidate('2.2.0~pre2240')
        self.assertIs(module.daily_candidate([daily, future, selected, older], '3.0.0~pre2254'), selected)
        self.assertIsNone(module.daily_candidate([daily, future], '3.0.0~pre2254'))
        self.assertIsNone(module.daily_candidate([selected], PLATFORM))
        headers = candidate('6.18.3-2254')
        self.assertIs(module.daily_candidate([headers], '3.0.0~pre2254'), headers)

    def test_stable_platform3_uses_release_agate_and_trixie(self):
        release = candidate('2.2.0', 'repo.sima.ai', 'agate')
        daily = candidate('2.2.0~git202609100513.abcdef0-1220')
        prerelease = candidate('2.2.0~pre2372', 'repo.sima.ai', 'agate')
        legacy = candidate('2.2.0', 'repo.sima.ai', 'bookworm')
        trixie = candidate('2.41', 'deb.debian.org', 'trixie')
        bookworm = candidate('2.36', 'deb.debian.org', 'bookworm')
        self.assertIs(module.daily_candidate([daily, prerelease, legacy, release], '3.0.0'), release)
        self.assertIs(module.daily_candidate([bookworm, trixie], '3.0.0'), trixie)
        snapshot = candidate('2.41', 'snapshot.debian.org', 'trixie-security')
        self.assertIs(module.daily_candidate([bookworm, snapshot], '3.0.0'), snapshot)
        self.assertIsNone(module.daily_candidate([daily, prerelease, legacy, bookworm], '3.0.0'))
        self.assertIsNone(module.daily_candidate([release], '3.0.0', '9.0'))

    def test_snapshot_target_ignores_newer_debian_host_packages(self):
        live = candidate('2.42', 'deb.debian.org', 'trixie')
        pinned = candidate('2.41', 'snapshot.debian.org', 'trixie')
        snapshot_only = frozenset({'snapshot.debian.org'})
        self.assertIs(module.daily_candidate([live, pinned], '3.0.0', debian_sites=snapshot_only), pinned)
        self.assertIsNone(module.daily_candidate([live], '3.0.0', debian_sites=snapshot_only))

    def test_target_debian_sites_follow_configured_sources(self):
        import apt_pkg

        saved = {key: apt_pkg.config.find(key) for key in ("Dir::Etc::sourcelist", "Dir::Etc::sourceparts")}
        self.addCleanup(lambda: [apt_pkg.config.set(k, v) for k, v in saved.items()])
        apt_pkg.init_system()
        live = "deb [arch=arm64] http://deb.debian.org/debian trixie main\n"
        snapshot = "deb [arch=arm64] https://snapshot.debian.org/archive/debian/20261117T143434Z trixie main\n"
        with tempfile.TemporaryDirectory() as directory:
            sources = Path(directory) / "sources.list"
            apt_pkg.config.set("Dir::Etc::sourcelist", str(sources))
            apt_pkg.config.set("Dir::Etc::sourceparts", "/dev/null")
            sources.write_text(live + snapshot)
            self.assertEqual(module.target_debian_sites(), {"snapshot.debian.org"})
            # Daily images and `sysroot update` read the live archive.
            sources.write_text(live)
            self.assertIn("deb.debian.org", module.target_debian_sites())

    def test_stable_platform3_accepts_official_tvm_git_version(self):
        version = '1.4.1~git202605280444.c66e7682-0'
        release = candidate(version, 'repo.sima.ai', 'agate')
        prerelease = candidate('1.4.1~pre2479', 'repo.sima.ai', 'agate')
        mirror = candidate(version)
        # Palette's unversioned dependency and Python's exact TVM pin.
        self.assertIs(module.daily_candidate([prerelease, mirror, release], '3.0.0'), release)
        self.assertIs(module.daily_candidate([release], '3.0.0', version), release)
        self.assertIsNone(module.daily_candidate([release], '3.0.0', '1.4.0'))
        self.assertIsNone(module.daily_candidate([prerelease, mirror], '3.0.0'))

    def test_all_package_native_cache_key_without_host_arch_fallback(self):
        all_package = SimpleNamespace(architecture="all")
        host_package = SimpleNamespace(architecture="amd64")
        target_package = SimpleNamespace(architecture="arm64")
        cache = {"palette": SimpleNamespace(versions=[all_package]),
                 "library": SimpleNamespace(versions=[host_package]),
                 "library:arm64": SimpleNamespace(versions=[target_package])}
        self.assertEqual(module.daily_package_versions(cache, "palette:arm64"), [all_package])
        self.assertEqual(module.daily_package_versions(cache, "library:arm64"), [target_package])
        self.assertEqual(module.daily_package_versions(cache, "library"), [target_package])
        del cache["library:arm64"]
        self.assertEqual(module.daily_package_versions(cache, "library:arm64"), [])

    def test_exact_and_minimum_dependency_constraints(self):
        versions = [candidate('3.0.0~git202609090513.abc1234-1218'), candidate('3.0.0~git202609080513.abc1234-1211')]
        self.assertIs(module.daily_candidate(versions, PLATFORM, versions[1].version), versions[1])
        self.assertIs(module.daily_candidate(versions, PLATFORM, versions[1].version, '>='), versions[0])
        self.assertIsNone(module.daily_candidate(versions, PLATFORM, '9.0', '>='))

    def test_debian13_only_and_daily_kernel_headers_preferred(self):
        host = candidate('99.0', 'ports.ubuntu.com', 'noble')
        bookworm = candidate('2.36', 'deb.debian.org', 'bookworm')
        trixie = candidate('2.41', 'deb.debian.org', 'trixie')
        self.assertIs(module.daily_candidate([host, trixie, bookworm], PLATFORM), trixie)
        self.assertIsNone(module.daily_candidate([host, bookworm], PLATFORM))
        headers = candidate('6.18.3-1218')
        self.assertIs(module.daily_candidate([candidate('6.19', 'deb.debian.org', 'trixie'), headers], PLATFORM), headers)

    def test_versioned_virtual_dependency_uses_provides(self):
        import apt_pkg

        saved_config = {key: apt_pkg.config.find(key) for key in apt_pkg.config.keys()}
        self.addCleanup(lambda: [apt_pkg.config.set(k, v) for k, v in saved_config.items()])
        self.addCleanup(apt_pkg.config.clear, "")
        abi = "qt6-base-private-abi"
        core = "libqt6core6t64"
        package_version = "6.8.2+dfsg-9+deb13u2"

        cache_factory = module.apt.Cache

        def package(name, version, depends="", provides=""):
            architecture = "all" if name == "simaai-palette-modalix" else "arm64"
            return (f"Package: {name}\nVersion: {version}\nArchitecture: {architecture}\n"
                    "Status: install ok installed\n"
                    + (f"Depends: {depends}\n" if depends else "")
                    + (f"Provides: {provides}\n" if provides else "")
                    + "Description: fixture\n\n")

        class ResolutionComplete(Exception):
            """Stop after runtime resolution, before download-directory creation."""

        cases = (
            ("6.8.2", package_version, False, ResolutionComplete),
            ("6.8.2", package_version, True, ResolutionComplete),
            ("6.8.1", "6.8.2", False, RuntimeError),
            ("", "6.8.2", False, RuntimeError),
        )
        for provided_version, version, preselected, expected in cases:
            with self.subTest(provided=provided_version, preselected=preselected):
                provides = f"{abi} (= {provided_version})" if provided_version else abi
                consumers = ("libqt6dbus6", "libqt6gui6")
                dependencies = [f"{core} (= {version})"] if preselected else []
                status = package(core, version, provides=provides)
                status += "".join(package(name, package_version, f"{abi} (= 6.8.2)")
                                  for name in consumers)
                status += package("simaai-palette-modalix", PLATFORM,
                                  ", ".join(dependencies + list(consumers)))
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "var/lib/dpkg/status"
                    path.parent.mkdir(parents=True)
                    path.write_text(status)
                    apt_pkg.config.set("APT::Architecture", "amd64")
                    cache_factory(rootdir=directory)  # Create APT directories before the stop hook.
                    with patch.dict(os.environ, {"SDK_APT_CHANNEL": "daily"}), \
                         patch.object(module.apt, "Cache", side_effect=lambda: cache_factory(rootdir=directory)), \
                         patch.object(module.apt.package.Version, "origins", property(
                             lambda v: candidate(v.version, "deb.debian.org", "trixie").origins)), \
                         patch.object(module, "update_apt_cache"), \
                         patch.object(module, "whitelist", [], create=True), \
                         patch.object(module.os, "makedirs", side_effect=ResolutionComplete), \
                         self.assertRaises(expected):
                        module.main("simaai-palette-modalix:arm64", PLATFORM, "6.18.3-1218",
                                    "/unused-downloads", "/unused-sysroot")

    def test_floating_daily_selector_uses_debian_ordering(self):
        with tempfile.TemporaryDirectory() as directory:
            packages = Path(directory) / "Packages"
            versions = ["3.0.0~git202609090513.9e68a68-9", "3.0.0~git202609090513.9e68a68-10"]
            packages.write_text("".join(f"Package: simaai-palette-modalix\nVersion: {v}\nArchitecture: all\n\n" for v in versions))
            env = {**os.environ, "PRE_RELEASE_BASE": "3.0.0", "GITHUB_REF_TYPE": "branch", "GITHUB_REF_NAME": "3.0.0-prep", "PRE_RELEASE_PACKAGES_FILE": str(packages)}
            output = subprocess.check_output(["bash", str(ROOT / "scripts/resolve-platform-config.sh")], env=env, text=True)
            self.assertIn("sdk_apt_channel=daily\n", output)
            self.assertIn(f"base_sdk_version={versions[1]}\n", output)

    def test_finalize_overlay_preserves_headers_without_downloading_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            libdir = root / "usr/lib/aarch64-linux-gnu"
            (libdir / "openblas-pthread").mkdir(parents=True)
            for name in ("libblas.so.3", "liblapack.so.3", "libopenblas.so.0"):
                (libdir / "openblas-pthread" / name).write_text("target library")
            header = root / "usr/include/linux/version.h"
            header.parent.mkdir(parents=True)
            header.write_text("Agate UAPI headers")
            apt = root / "apt-get"
            apt.write_text("#!/bin/sh\nexit 87\n")
            apt.chmod(0o755)
            subprocess.run(["bash", str(ROOT / "scripts/install-sysroot-overlay.sh"),
                            str(root), "--finalize-only"],
                           env={**os.environ, "PATH": f"{root}:" + os.environ["PATH"]}, check=True)
            self.assertEqual(header.read_text(), "Agate UAPI headers")
            for name in ("libblas.so", "liblapack.so", "libopenblas.so"):
                self.assertEqual((libdir / name).read_text(), "target library")

    def test_daily_sdk_rejects_legacy_install_before_apt(self):
        with tempfile.TemporaryDirectory() as directory:
            metadata = Path(directory) / "sdk-release"
            metadata.write_text("Platform Base = 3.0.0\nPlatform Channel = daily\n")
            result = subprocess.run(["bash", str(ROOT / "scripts/sysroot.sh"), "install", "libpgm-dev"],
                                    env={**os.environ, "SDK_RELEASE_FILE": str(metadata)},
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("select development packages with SDK_PKG_LIST during update or rebuild", result.stderr)

    def test_wrapper_keeps_kernel_version_and_extra_packages_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            capture = root / "args.json"
            python = root / "capture-python"
            python.write_text("#!/usr/bin/python3\nimport json,sys\nfrom pathlib import Path\nPath(" + repr(str(capture)) + ").write_text(json.dumps(sys.argv[1:]))\n")
            python.chmod(0o755)
            validator = root / "validate-sysroot-package-versions.sh"
            validator.write_text("#!/bin/sh\nexit 0\n")
            validator.chmod(0o755)
            env = {**os.environ, "PATH": f"{root}:" + os.environ["PATH"],
                   "SDK_APT_CHANNEL": "daily", "SDK_SYSROOT_PYTHON": str(python),
                   "SYSROOT": str(root / "sysroot"), "SYSROOT_UPDATE_DOWNLOAD_DIR": str(root),
                   "SDK_LINUX_LIBC_VERSION": "6.18.3-1218", "MINIMAL_IMAGE": "0"}
            subprocess.run(["bash", str(ROOT / "scripts/setup-sdk-sysroot.sh"), PLATFORM, "libgrpc-dev"], env=env, check=True)
            args = json.loads(capture.read_text())
            self.assertEqual(args[1:4], ["modalix", PLATFORM, "6.18.3-1218"])
            self.assertIn("libgrpc-dev", args[4].split(","))
            self.assertIn("python3-dev", args[4].split(","))
            self.assertIn("libcamera-dev", args[4].split(","))
            self.assertNotIn("appcomplex-dev", args[4].split(","))
            self.assertNotIn("simaai-memory-lib-dev", args[4].split(","))
            env["SDK_APT_CHANNEL"] = "pre-release"
            subprocess.run(["bash", str(ROOT / "scripts/setup-sdk-sysroot.sh"), "3.0.0~pre2372", "libgrpc-dev"], env=env, check=True)
            master_args = json.loads(capture.read_text())
            self.assertNotIn("appcomplex-dev", master_args[4].split(","))
            self.assertNotIn("simaai-memory-lib-dev", master_args[4].split(","))
            self.assertIn("a65apps-dev", master_args[4].split(","))
            self.assertIn("libcamera-dev", master_args[4].split(","))
            self.assertIn("libgrpc-dev", master_args[4].split(","))



if __name__ == '__main__':
    unittest.main()
