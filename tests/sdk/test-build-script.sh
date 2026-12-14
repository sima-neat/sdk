#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

mkdir -p "${TMP_DIR}/bin"
cat > "${TMP_DIR}/bin/docker" <<'SH'
#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "buildx" && "${2:-}" == "version" ]]; then
  exit 0
fi

printf '%s\n' "$@" > "${DOCKER_ARGS_LOG:?}"
SH
chmod +x "${TMP_DIR}/bin/docker"

cat > "${TMP_DIR}/bin/curl" <<'SH'
#!/usr/bin/env bash
set -euo pipefail

printf '%s' 'abcdef123456'
SH
chmod +x "${TMP_DIR}/bin/curl"

# The bundling checks need a full SDK, also on a branch whose manifest is
# platform-only (the image Vulcan's CI snapshot is made from).
python3 - "${ROOT_DIR}/deps/manifest.json" "${TMP_DIR}/full.json" <<'PYTEST'
import json, sys
from pathlib import Path
manifest = json.loads(Path(sys.argv[1]).read_text())
manifest['platform-only'] = False
Path(sys.argv[2]).write_text(json.dumps(manifest))
PYTEST

run_build() {
  SDK_DEPS_MANIFEST="${SDK_DEPS_MANIFEST:-${TMP_DIR}/full.json}" \
    DOCKER_ARGS_LOG="${TMP_DIR}/docker-args" \
    PATH="${TMP_DIR}/bin:${PATH}" \
    SDK_APT_CHANNEL="${SDK_APT_CHANNEL:-}" \
    SDK_SYSROOT_RESOLVER="${SDK_SYSROOT_RESOLVER:-${ROOT_DIR}/tests/sdk/fake-resolve-sysroot.py}" \
    DOCKER_PLATFORM=linux/amd64 \
    NEAT_CORE_SOURCE_REF=1111111111111111111111111111111111111111 \
    NEAT_APPS_SOURCE_REF=2222222222222222222222222222222222222222 \
    CONTEXT_DIR="${ROOT_DIR}" \
    DOCKERFILE="${ROOT_DIR}/Dockerfile" \
    "$@"
}

assert_arg() {
  local expected="$1"
  if ! grep -Fqx -- "${expected}" "${TMP_DIR}/docker-args"; then
    echo "Missing expected Docker argument: ${expected}" >&2
    cat "${TMP_DIR}/docker-args" >&2
    exit 1
  fi
}

BUILDX_OUTPUT=push \
BUILDX_CACHE_FROM="ghcr.io/sima-neat/sdk-buildcache:test-x86_64 ghcr.io/sima-neat/sdk-buildcache:develop-x86_64" \
BUILDX_CACHE_TO=ghcr.io/sima-neat/sdk-buildcache:test-x86_64 \
BUILDX_PROVENANCE=false \
  run_build "${ROOT_DIR}/build.sh" example/sdk test

assert_arg buildx
assert_arg build
assert_arg --push
assert_arg linux/amd64
assert_arg type=registry,ref=ghcr.io/sima-neat/sdk-buildcache:develop-x86_64
assert_arg type=registry,ref=ghcr.io/sima-neat/sdk-buildcache:test-x86_64
assert_arg type=registry,ref=ghcr.io/sima-neat/sdk-buildcache:test-x86_64,mode=max,oci-mediatypes=true,image-manifest=true
assert_arg --provenance=false
assert_arg NEAT_CORE_SOURCE_REF=1111111111111111111111111111111111111111
assert_arg NEAT_CORE_SOURCE_REASON=
grep -Eq '^NEAT_CORE_RESOLUTION_ATTEMPT=(local-[0-9]{14}-[0-9]+|[0-9]+-[0-9]+)$' "${TMP_DIR}/docker-args"
assert_arg NEAT_APPS_SOURCE_REF=2222222222222222222222222222222222222222
assert_arg "SIMA_CLI_REF=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["sima-cli"]["ref"])' "${ROOT_DIR}/deps/manifest.json")"
assert_arg SIMA_CLI_VERSION=latest
assert_arg example/sdk:test

SIMA_CLI_REF=main:latest BUILDX_OUTPUT=load \
  run_build "${ROOT_DIR}/build.sh" example/sdk branch-cli
assert_arg SIMA_CLI_REF=main
assert_arg SIMA_CLI_VERSION=abcdef123456
assert_arg SDK_CROSS_TOOLCHAIN_IMAGE=debian:trixie
assert_arg example/sdk:branch-cli

BUILDX_OUTPUT=load run_build "${ROOT_DIR}/build.sh" example/sdk local
assert_arg --load
assert_arg example/sdk:local

if BUILDX_OUTPUT=invalid run_build "${ROOT_DIR}/build.sh" example/sdk invalid >/dev/null 2>&1; then
  echo "Expected an unsupported Buildx output mode to fail." >&2
  exit 1
fi

palette_marker_line="$(grep -nF "SDK Version = %s_Palette_SDK" "${ROOT_DIR}/Dockerfile" | head -n 1 | cut -d: -f1)"
sima_cli_install_line="$(grep -nF 'install-sima-cli.sh &&' "${ROOT_DIR}/Dockerfile" | tail -n 1 | cut -d: -f1)"
resource_install_line="$(grep -nF 'install-neat-resources.sh' "${ROOT_DIR}/Dockerfile" | tail -n 1 | cut -d: -f1)"
release_marker_line="$(grep -nF 'write-sdk-release.sh &&' "${ROOT_DIR}/Dockerfile" | tail -n 1 | cut -d: -f1)"

if (( palette_marker_line >= sima_cli_install_line )); then
  echo "The stable Palette SDK marker must exist before sima-cli installs dependencies." >&2
  exit 1
fi
if (( release_marker_line <= resource_install_line )); then
  echo "The volatile SDK release marker must remain after dependency/resource layers." >&2
  exit 1
fi

dockerfile="${ROOT_DIR}/Dockerfile"
workflow="${ROOT_DIR}/.github/workflows/docker-build.yml"
readme="${ROOT_DIR}/README.md"
# Editor inputs, including build ARGs, must stay outside the GCC parent stage.
python3 - "${dockerfile}" <<'PYTEST'
import pathlib
import sys

source = pathlib.Path(sys.argv[1]).read_text()
platform, final = source.rsplit("FROM sdk-platform\n", 1)
for editor_input in (
    "COPY scripts/sdk-component-pins.py",
    "    component_pins=",
    "COPY vscode-extension/package.json",
    "COPY tools/brand_code_server.py",
    "COPY scripts/install-neat-vscode-extension.py",
):
    assert editor_input not in platform, f"Editor input invalidates GCC: {editor_input}"
    assert editor_input in final, f"Editor input missing from final image: {editor_input}"
PYTEST
grep -Fq '      binutils \' "${dockerfile}"
node "${ROOT_DIR}/scripts/components-catalog.js" validate
grep -Eq '^ARG DOCKER_CLI_VERSION=[0-9]+[.][0-9]+[.][0-9]+$' "${dockerfile}"
grep -Eq '^ARG DOCKER_BUILDX_VERSION=[0-9]+[.][0-9]+[.][0-9]+$' "${dockerfile}"
grep -Fq '/usr/local/lib/docker/cli-plugins/docker-buildx' "${dockerfile}"
grep -Fq 'docker buildx version | grep -F "v${DOCKER_BUILDX_VERSION}"' "${dockerfile}"
grep -Fq 'uses: docker/setup-qemu-action@v4' "${workflow}"
grep -Fq 'platforms: arm64' "${workflow}"
grep -Fq '"${SCRIPT_DIR}/container-build/run-sdk-image.sh" "${IMAGE_REF}"' "${ROOT_DIR}/tests/sdk/run-smoke-tests.sh"
grep -Fq 'Skipping SDK container-build smoke test: Neat Core is not installed.' "${ROOT_DIR}/tests/sdk/container-build/run.sh"
grep -Fq "Hello from sima-neat" "${ROOT_DIR}/tests/sdk/container-build/run.sh"
grep -Fq 'ENTRYPOINT ["/usr/local/bin/sima_neat_hello"]' "${ROOT_DIR}/tests/sdk/container-build/context/Dockerfile"
grep -Fq 'Palette SDK 3.0 and newer containers automatically receive access' "${readme}"
grep -Fq 'com.sima.sdk.platform.version="${BASE_SDK_VERSION}"' "${dockerfile}"
grep -Fq 'node /usr/local/bin/components-catalog.js install-cli /usr/local/share/sima-sdk/components.json' "${dockerfile}"
if grep -q '^ARG CODEX_CLI_VERSION=' "${dockerfile}"; then exit 1; fi
if grep -Fq 'apt-get purge -y npm' "${dockerfile}"; then
  echo "The SDK must retain npm so sudo codex update can update the global Codex installation." >&2
  exit 1
fi
grep -Fq 'components.json' "${readme}"
grep -Fq -- '--mount=type=cache,id=sima-sdk-debs-v1,target=/var/cache/sima-sdk-debs,sharing=locked' "${dockerfile}"
grep -Fq 'SYSROOT_UPDATE_DOWNLOAD_DIR=/var/cache/sima-sdk-debs' "${dockerfile}"
grep -Fq 'path: .buildkit-cache/sima-sdk-debs' "${workflow}"
grep -Fq "key: sdk-debs-v1-\${{ runner.os }}-\${{ needs.resolve-platform-config.outputs.base_sdk_version }}-\${{ hashFiles('Dockerfile', 'scripts/setup-sdk-sysroot.sh', 'scripts/simaai_setup_sdk.py') }}-\${{ github.run_id }}-\${{ github.run_attempt }}" "${workflow}"
grep -Fq "sdk-debs-v1-\${{ runner.os }}-\${{ needs.resolve-platform-config.outputs.base_sdk_version }}-\${{ hashFiles('Dockerfile', 'scripts/setup-sdk-sysroot.sh', 'scripts/simaai_setup_sdk.py') }}-" "${workflow}"
grep -Fq 'reproducible-containers/buildkit-cache-dance@5de31fc1534ed8789e63d41ea933c5df9944a261' "${workflow}"
grep -Fq '"target": "/var/cache/sima-sdk-debs"' "${workflow}"
grep -Fq '"id": "sima-sdk-debs-v1"' "${workflow}"
grep -Fq 'skip-extraction: false' "${workflow}"
if grep -Fq 'skip-extraction: ${{ steps.sdk-deb-cache.outputs.cache-hit }}' "${workflow}"; then
  echo "An exact cache hit must not suppress persistence of repaired packages." >&2
  exit 1
fi
if grep -Fq 'shutil.rmtree(dldir' "${ROOT_DIR}/scripts/simaai_setup_sdk.py"; then
  echo "The persistent package cache must not be deleted before each SDK build." >&2
  exit 1
fi

installer_script="${ROOT_DIR}/scripts/install-sima-cli.sh"
grep -Fq 'installer_source_commit=6c29a46682bc74a5e95dd2410e8653c7c5264c53' "${installer_script}"
grep -Fq 'raw.githubusercontent.com/sima-neat/sima-cli/${installer_source_commit}/scripts/install/install.py' "${installer_script}"
grep -Fq 'installer_sha256=9d7acf0bfb24f7b32abd305754359744f1034bbd1a440b6310037eef90696c25' "${installer_script}"
if grep -Fq 'artifacts.neat.sima.ai/sima-cli/install.py' "${installer_script}"; then
  echo "The SDK must not checksum a mutable sima-cli installer URL." >&2
  exit 1
fi

echo "SDK build helper tests passed."

SDK_APT_CHANNEL=daily BASE_SDK_VERSION=3.0.0~git202609090513.9e68a68-1218 \
  run_build "${ROOT_DIR}/build.sh" example/sdk agate
assert_arg SDK_APT_CHANNEL=daily
assert_arg SDK_CROSS_TOOLCHAIN_IMAGE=debian:trixie
assert_arg BASE_SDK_VERSION=3.0.0~git202609090513.9e68a68-1218
assert_arg NEAT_CORE_SOURCE_REF=1111111111111111111111111111111111111111
assert_arg SDK_PLATFORM_ONLY=0
assert_arg NEAT_CORE_SOURCE_REASON=
assert_arg NEAT_APPS_SOURCE_REF=2222222222222222222222222222222222222222

# With no platform overrides, the build follows elxr_version in deps/manifest.json
# (resolved here by the offline fake resolver) and bundles Core/Apps.
read -r manifest_channel manifest_version _ < <(
  python3 "${ROOT_DIR}/tests/sdk/fake-resolve-sysroot.py" --manifest "${ROOT_DIR}/deps/manifest.json" --receipt /dev/null --expect)
cat > "${TMP_DIR}/Packages" <<'EOF'
Package: simaai-palette-modalix
Version: 3.0.0~git202609090314.abcdef0-1211
Architecture: all

Package: simaai-palette-modalix
Version: 3.0.0~git202609090314.abcdef0-1218
Architecture: all
EOF
env -u SDK_APT_CHANNEL -u BASE_SDK_VERSION \
  SDK_DEPS_MANIFEST="${TMP_DIR}/full.json" \
  DOCKER_ARGS_LOG="${TMP_DIR}/docker-args" PATH="${TMP_DIR}/bin:${PATH}" \
  PRE_RELEASE_PACKAGES_FILE="${TMP_DIR}/Packages" SDK_PKG_LIST=libpgm-dev DOCKER_PLATFORM=linux/amd64 \
  GITHUB_REF_NAME=3.1.0-prep GITHUB_REF_TYPE=branch \
  SDK_SYSROOT_RESOLVER="${ROOT_DIR}/tests/sdk/fake-resolve-sysroot.py" \
  NEAT_CORE_SOURCE_REF=1111111111111111111111111111111111111111 \
  NEAT_APPS_SOURCE_REF=2222222222222222222222222222222222222222 \
  BUILDX_OUTPUT=load "${ROOT_DIR}/build.sh" example/sdk manifest-default
assert_arg "SDK_APT_CHANNEL=${manifest_channel}"
assert_arg SDK_CROSS_TOOLCHAIN_IMAGE=debian:trixie
assert_arg "BASE_SDK_VERSION=${manifest_version}"
assert_arg NEAT_CORE_SOURCE_REF=1111111111111111111111111111111111111111
assert_arg NEAT_APPS_SOURCE_REF=2222222222222222222222222222222222222222
assert_arg SDK_PKG_LIST=libpgm-dev

# An explicitly platform-only manifest still skips source bundling.
python3 - "${ROOT_DIR}/deps/manifest.json" "${TMP_DIR}/platform-only.json" <<'PYTEST'
import json, sys
from pathlib import Path
manifest = json.loads(Path(sys.argv[1]).read_text())
manifest['platform-only'] = True
Path(sys.argv[2]).write_text(json.dumps(manifest))
PYTEST
SDK_DEPS_MANIFEST="${TMP_DIR}/platform-only.json" SDK_APT_CHANNEL="${manifest_channel}" \
  run_build "${ROOT_DIR}/build.sh" example/sdk platform-only
assert_arg SDK_PLATFORM_ONLY=1
assert_arg NEAT_CORE_SOURCE_REF=
assert_arg NEAT_APPS_SOURCE_REF=
assert_arg 'NEAT_CORE_SOURCE_REASON=platform-only SDK does not bundle Core'

# A channel that disagrees with the manifest's platform needs an explicit version.
other_channel=release
[[ "${manifest_channel}" == release ]] && other_channel=daily
if SDK_APT_CHANNEL="${other_channel}" run_build "${ROOT_DIR}/build.sh" example/sdk mismatch \
    >"${TMP_DIR}/mismatch.out" 2>"${TMP_DIR}/mismatch.err"; then
  echo "A channel that disagrees with the manifest was accepted." >&2
  exit 1
fi
grep -Fq "differs from the manifest" "${TMP_DIR}/mismatch.err"

# An explicit version needs an explicit channel.
if env -u SDK_APT_CHANNEL DOCKER_ARGS_LOG="${TMP_DIR}/docker-args" PATH="${TMP_DIR}/bin:${PATH}" \
    BASE_SDK_VERSION=3.0.0~pre2372 DOCKER_PLATFORM=linux/amd64 \
    "${ROOT_DIR}/build.sh" example/sdk no-channel >"${TMP_DIR}/no-channel.out" 2>"${TMP_DIR}/no-channel.err"; then
  echo "BASE_SDK_VERSION without SDK_APT_CHANNEL was accepted." >&2
  exit 1
fi
grep -Fq "needs SDK_APT_CHANNEL" "${TMP_DIR}/no-channel.err"

# Neither build.sh nor the Dockerfile may carry a platform build default.
if grep -Eq '~git[0-9]{12}\.[0-9a-f]+-[0-9]+' "${ROOT_DIR}/build.sh" "${ROOT_DIR}/Dockerfile" "${ROOT_DIR}/scripts/write-sdk-release.sh"; then
  echo "A platform build is hard-coded; select it with elxr_version in deps/manifest.json." >&2
  exit 1
fi

# Master pre-release builds retain Core and Apps without an override flag.
SDK_APT_CHANNEL=pre-release BASE_SDK_VERSION=3.0.0~pre2372 \
  run_build "${ROOT_DIR}/build.sh" example/sdk master
assert_arg SDK_APT_CHANNEL=pre-release
assert_arg NEAT_CORE_SOURCE_REF=1111111111111111111111111111111111111111
assert_arg NEAT_APPS_SOURCE_REF=2222222222222222222222222222222222222222
assert_arg BASE_SDK_VERSION=3.0.0~pre2372

# Decide whether to bundle only after resolving a master selector from daily defaults.
cat > "${TMP_DIR}/MasterPackages" <<'EOF'
Package: simaai-palette-modalix
Version: 3.0.0~pre2372
Architecture: all
EOF
# Tags refuse such a selector, so this must not inherit a tag from CI.
SDK_APT_CHANNEL=daily BASE_SDK_VERSION=3.0.0~pre2372 GITHUB_REF_TYPE=branch \
  PRE_RELEASE_PACKAGES_FILE="${TMP_DIR}/MasterPackages" \
  run_build "${ROOT_DIR}/build.sh" example/sdk resolved-master
assert_arg SDK_APT_CHANNEL=pre-release
assert_arg NEAT_CORE_SOURCE_REF=1111111111111111111111111111111111111111
assert_arg NEAT_APPS_SOURCE_REF=2222222222222222222222222222222222222222

# Execute the actual build-time marker command without writing to /etc.
python3 - "${ROOT_DIR}/Dockerfile" <<'PYTEST'
import os
from pathlib import Path
import subprocess
import sys
import tempfile

source = Path(sys.argv[1]).read_text()
start = source.index('RUN platform_version=')
command = source[start + 4:source.index('\n\n', start)].replace('/etc/sdk-release', 'sdk-release')
with tempfile.TemporaryDirectory() as directory:
    version_file = Path(directory) / 'platform-version'
    for version in ('3.0.0', '3.0.0~pre2372', '3.0.0~git202610260120.b3607b4-2381', '2.1.2.3'):
        version_file.write_text(version + '\n')
        subprocess.run(['/bin/sh', '-ec', command], cwd=directory,
                       env=dict(os.environ, SDK_PLATFORM_VERSION_FILE=str(version_file)), check=True)
        fields = dict(line.split(' = ', 1) for line in (Path(directory) / 'sdk-release').read_text().splitlines())
        assert fields['Platform Version'] == version
        assert fields['SDK Version'] == version + '_Palette_SDK'
        assert fields['Platform Base'] == version.split('~', 1)[0]
        # sima-cli's numeric compatibility comparison must accept this field.
        assert tuple(map(int, fields['Platform Base'].split('.')))
PYTEST

# Exercise Core-layer ordering and error propagation with no network or root writes.
python3 - "${ROOT_DIR}/Dockerfile" <<'PYTEST'
import os
from pathlib import Path
import subprocess
import sys
import tempfile

source = Path(sys.argv[1]).read_text()
start = source.index('RUN echo "Neat Core resolution attempt:')
command = source[start + 4:source.index('\n\n', start)]
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    for name, script in {
        'apt-get': 'echo apt >> "$CALL_LOG"; exit "${APT_STATUS:-0}"',
        'install-neat-resources.sh': 'echo "core $*" >> "$CALL_LOG"; exit "${CORE_STATUS:-0}"',
        'rm': 'echo cleanup >> "$CALL_LOG"',
    }.items():
        path = root / name
        path.write_text('#!/bin/sh\n' + script + '\n')
        path.chmod(0o755)
    for channel, platform_only, apt_status, core_status, expected, status in (
        ('daily', 1, 0, 0, ['core --skip platform-only SDK does not bundle Core'], 0),
        ('daily', 0, 0, 0, ['apt', 'core ', 'cleanup'], 0),
        ('pre-release', 0, 0, 0, ['apt', 'core ', 'cleanup'], 0),
        ('release', 0, 0, 0, ['apt', 'core ', 'cleanup'], 0),
        ('pre-release', 0, 42, 0, ['apt'], 42),
        ('pre-release', 0, 0, 43, ['apt', 'core '], 43),
    ):
        log = root / 'calls'
        log.write_text('')
        env = dict(os.environ, PATH=str(root) + ':' + os.environ['PATH'],
                   CALL_LOG=str(log), SDK_APT_CHANNEL=channel, SDK_PLATFORM_ONLY=str(platform_only),
                   APT_STATUS=str(apt_status), CORE_STATUS=str(core_status))
        result = subprocess.run(['/bin/sh', '-c', command], env=env, capture_output=True, text=True)
        assert result.returncode == status, (channel, result)
        assert log.read_text().splitlines() == expected, log.read_text()
PYTEST

# Execute publication metadata logic for stable, weekly, and malformed tags.
python3 - "${ROOT_DIR}/.github/workflows/docker-build.yml" <<'PYTEST'
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
source = Path(sys.argv[1]).read_text()
start = source.index('          release_tag=""')
end = source.index('        env:', start)
command = 'set -euo pipefail\nmkdir -p image-metadata\n' + textwrap.dedent(source[start:end])
with tempfile.TemporaryDirectory() as directory:
    for tag, expected_line, status in (
        ('v3.1.0_weekly_B3120', '', 0),
        ('v3.1.0', 'release-3.1', 0),
        ('v3.1.0_bad', '', 1),
    ):
        env = dict(os.environ, GITHUB_REF='refs/tags/' + tag,
                   GITHUB_REF_NAME=tag, GITHUB_SHA='abc123', IMAGE_NAME='ghcr.io/sima-neat/sdk')
        result = subprocess.run(['bash', '-c', command], cwd=directory, env=env, capture_output=True, text=True)
        assert result.returncode == status, (tag, result)
        if status == 0:
            metadata = dict(line.split('=', 1) for line in (Path(directory) / 'image-metadata/image.env').read_text().splitlines())
            assert metadata['release_tag'] == tag
            assert metadata['release_line_ref'] == expected_line
            assert metadata['promote_latest'] == 'false'
            assert metadata['release_latest_tag'] == ('v3.1-latest' if expected_line else '')
PYTEST

# Weekly snapshots publish their exact tag without changing stable-line metadata.
python3 - "${ROOT_DIR}/.github/workflows/docker-build.yml" <<'PYTEST'
from pathlib import Path
import sys
source = Path(sys.argv[1]).read_text()
job = source.split('  retarget-release-line-install-stub:', 1)[1]
condition = next(line.strip() for line in job.splitlines() if line.strip().startswith('if:'))
assert "startsWith(github.ref, 'refs/tags/v')" in condition
assert "!contains(github.ref_name, '_weekly_B')" in condition
PYTEST
