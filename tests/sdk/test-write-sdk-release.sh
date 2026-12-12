#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WRITER="${ROOT_DIR}/scripts/write-sdk-release.sh"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

export SDK_DEPS_MANIFEST="${ROOT_DIR}/deps/manifest.json"

tmpdir="$(mktemp -d)"
trap 'rm -rf "${tmpdir}"' EXIT

SDK_RELEASE_FILE="${tmpdir}/platform-release" \
SDK_RELEASE_REF=develop-abcdef1 \
BASE_SDK_VERSION=3.0.0~pre4460 \
SDK_APT_CHANNEL=pre-release \
REQUESTED_PRE_RELEASE_BASE=3.0.0 \
SDK_GIT_BRANCH=develop \
SDK_GIT_HASH=abcdef1 \
  "${WRITER}"

grep -Fxq 'SDK Profile = platform-cross' "${tmpdir}/platform-release" || fail "profile missing"
grep -Fxq 'Platform Version = 3.0.0~pre4460' "${tmpdir}/platform-release" || fail "exact platform version missing"
grep -Fxq 'Platform Base = 3.0.0' "${tmpdir}/platform-release" || fail "platform base missing"
grep -Fxq 'Platform Channel = pre-release' "${tmpdir}/platform-release" || fail "channel missing"
grep -Fxq 'Requested Pre-release Base = 3.0.0' "${tmpdir}/platform-release" || fail "requested selector missing"
grep -Fxq 'Neat Core = not bundled' "${tmpdir}/platform-release" || fail "Core status missing"
sdk_version="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["sdk-version"])' "${SDK_DEPS_MANIFEST}")"
grep -Fxq "SDK Version = ${sdk_version}_Palette_SDK_neat_develop_abcdef1" "${tmpdir}/platform-release" || fail "develop SDK version must come from the manifest"

# The committed sdk-version may equal platform-version; a distinct value shows
# the branch SDK version comes from sdk-version and nothing else.
python3 - "${SDK_DEPS_MANIFEST}" "${tmpdir}/distinct-manifest.json" <<'PY'
import json, sys
manifest = json.load(open(sys.argv[1]))
manifest["sdk-version"] = "9.8.7"
json.dump(manifest, open(sys.argv[2], "w"))
PY
SDK_DEPS_MANIFEST="${tmpdir}/distinct-manifest.json" \
SDK_RELEASE_FILE="${tmpdir}/distinct-release" \
SDK_RELEASE_REF=develop-abcdef1 \
BASE_SDK_VERSION=3.0.0~pre4460 \
SDK_APT_CHANNEL=pre-release \
SDK_GIT_BRANCH=develop \
SDK_GIT_HASH=abcdef1 \
  "${WRITER}"
grep -Fxq 'SDK Version = 9.8.7_Palette_SDK_neat_develop_abcdef1' "${tmpdir}/distinct-release" || fail "branch SDK version must come from sdk-version"

SDK_RELEASE_FILE="${tmpdir}/stable-release" \
SDK_RELEASE_REF=v3.0.0 \
BASE_SDK_VERSION=3.0.0 \
SDK_APT_CHANNEL=release \
  "${WRITER}"

grep -Fxq 'Neat Core = bundled' "${tmpdir}/stable-release" || fail "stable Core status changed"
grep -Fxq 'SDK Version = 3.0.0_Palette_SDK_neat_v3.0.0' "${tmpdir}/stable-release" || fail "tag release format changed"

# SDK patch releases retain their identity independently of the platform base.
SDK_RELEASE_FILE="${tmpdir}/patch-release" \
SDK_RELEASE_REF=v3.0.0.1 \
BASE_SDK_VERSION=3.0.0 \
SDK_APT_CHANNEL=release \
  "${WRITER}"
grep -Fxq 'SDK Release = v3.0.0.1' "${tmpdir}/patch-release" || fail "SDK patch release missing"
grep -Fxq 'SDK Version = 3.0.0.1_Palette_SDK_neat_v3.0.0.1' "${tmpdir}/patch-release" || fail "SDK patch version lost"
grep -Fxq 'Platform Version = 3.0.0' "${tmpdir}/patch-release" || fail "platform version changed"
grep -Fxq 'Platform Base = 3.0.0' "${tmpdir}/patch-release" || fail "platform base changed"

cat > "${tmpdir}/core-status" <<'EOF'
Neat Core = not bundled
Neat Core Requested = core@v0.4.0
Neat Core Reason = requested Core artifact is not published yet
EOF

SDK_RELEASE_FILE="${tmpdir}/stable-without-core-release" \
NEAT_CORE_STATUS_FILE="${tmpdir}/core-status" \
SDK_RELEASE_REF=develop-abcdef1 \
BASE_SDK_VERSION=3.0.0 \
SDK_APT_CHANNEL=release \
  "${WRITER}"

grep -Fxq 'SDK Profile = platform-cross' "${tmpdir}/stable-without-core-release" || fail "Core-less stable SDK profile was incorrect"
grep -Fxq 'Platform Channel = release' "${tmpdir}/stable-without-core-release" || fail "Core-less stable SDK lost its release channel"
grep -Fxq 'Neat Core = not bundled' "${tmpdir}/stable-without-core-release" || fail "Core-less stable SDK status was incorrect"
grep -Fxq 'Neat Core Requested = core@v0.4.0' "${tmpdir}/stable-without-core-release" || fail "requested Core target missing"
grep -Fxq 'Neat Core Reason = requested Core artifact is not published yet' "${tmpdir}/stable-without-core-release" || fail "Core skip reason missing"

SDK_RELEASE_FILE="${tmpdir}/daily-release" \
NEAT_CORE_STATUS_FILE="${tmpdir}/missing" \
SDK_APT_CHANNEL=daily \
BASE_SDK_VERSION=3.0.0~git202609090513.9e68a68-1218 \
  "${WRITER}"
grep -Fxq 'Platform Base = 3.0.0' "${tmpdir}/daily-release" || fail "daily base missing"
grep -Fxq 'Platform Repository = https://debian.neat.sima.ai/daily' "${tmpdir}/daily-release" || fail "daily repository missing"
grep -Fxq 'SDK Profile = platform-cross' "${tmpdir}/daily-release" || fail "daily profile incorrect"
grep -Fxq 'Neat Core = not bundled' "${tmpdir}/daily-release" || fail "daily unexpectedly bundles Core"

echo "sdk release metadata tests passed"

# The writer has no platform defaults: the image build always passes both.
for missing in BASE_SDK_VERSION SDK_APT_CHANNEL; do
  if SDK_RELEASE_FILE="${tmpdir}/defaults" NEAT_CORE_STATUS_FILE="${tmpdir}/missing" \
      BASE_SDK_VERSION=3.0.0 SDK_APT_CHANNEL=release env -u "${missing}" "${WRITER}" 2>"${tmpdir}/defaults.err"; then
    fail "writer accepted a missing ${missing}"
  fi
  grep -Fq "${missing} is required" "${tmpdir}/defaults.err" || fail "missing ${missing} error was unclear"
done
