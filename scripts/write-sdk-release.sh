#!/usr/bin/env bash

set -euo pipefail

output="${SDK_RELEASE_FILE:-/etc/sdk-release}"
sdk_release_ref="${SDK_RELEASE_REF:-unknown-nogit}"
platform_version="${BASE_SDK_VERSION:?BASE_SDK_VERSION is required}"
platform_base="${platform_version%%~*}"
platform_channel="${SDK_APT_CHANNEL:?SDK_APT_CHANNEL is required}"
requested_pre_release_base="${REQUESTED_PRE_RELEASE_BASE:-none}"
sdk_git_branch="${SDK_GIT_BRANCH:-unknown}"
sdk_git_hash="${SDK_GIT_HASH:-nogit}"
core_status_file="${NEAT_CORE_STATUS_FILE:-/var/lib/sima-sdk/neat-core-release}"

if [[ -z "${requested_pre_release_base}" ]]; then
  requested_pre_release_base="none"
fi

case "${platform_channel}" in
  release)
    platform_repository="https://repo.sima.ai/elxr/deb/release"
    default_core_status="bundled"
    ;;
  daily)
    platform_repository="https://debian.neat.sima.ai/daily"
    default_core_status="not bundled"
    ;;
  pre-release)
    platform_repository="https://debian.neat.sima.ai/pre-release"
    default_core_status="not bundled"
    ;;
  *)
    echo "Unsupported SDK_APT_CHANNEL: ${platform_channel}" >&2
    exit 1
    ;;
esac

core_status="${default_core_status}"
core_requested="unknown"
core_reason="status inferred from platform channel"
if [[ -r "${core_status_file}" ]]; then
  core_status="$(awk -F= '$1 ~ /^Neat Core[[:space:]]*$/ {sub(/^[[:space:]]+/, "", $2); print $2; exit}' "${core_status_file}")"
  core_requested="$(awk -F= '$1 ~ /^Neat Core Requested[[:space:]]*$/ {sub(/^[[:space:]]+/, "", $2); print $2; exit}' "${core_status_file}")"
  core_reason="$(awk -F= '$1 ~ /^Neat Core Reason[[:space:]]*$/ {sub(/^[[:space:]]+/, "", $2); print $2; exit}' "${core_status_file}")"
  [[ -n "${core_status}" ]] || core_status="${default_core_status}"
  [[ -n "${core_requested}" ]] || core_requested="unknown"
  [[ -n "${core_reason}" ]] || core_reason="not recorded"
fi

case "${core_status}" in
  bundled)
    sdk_profile="full"
    ;;
  "not bundled")
    sdk_profile="platform-cross"
    ;;
  *)
    echo "Unsupported Neat Core status: ${core_status}" >&2
    exit 1
    ;;
esac

if [[ "${sdk_release_ref}" =~ ^v([0-9]+[.][0-9]+[.][0-9]+([.][0-9]+)?)$ ]]; then
  sdk_version="${BASH_REMATCH[1]}_Palette_SDK_neat_${sdk_release_ref}"
  elxr_version="${platform_version}_release_neat_${sdk_release_ref}"
else
  # Branch images have a versioned SDK identity independent of their platform packages.
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  manifest="${SDK_DEPS_MANIFEST:-/usr/local/share/sima-sdk/deps/manifest.json}"
  if [[ -z "${SDK_DEPS_MANIFEST:-}" && ! -f "${manifest}" ]]; then
    manifest="${script_dir}/../deps/manifest.json"
  fi
  sdk_base_version="$(python3 - "${manifest}" <<'PYVERSION'
import json
import re
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    version = json.load(handle).get("sdk-version", "")
if not isinstance(version, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", version):
    raise SystemExit("deps manifest must define a numeric sdk-version")
print(version)
PYVERSION
  )"
  sdk_version="${sdk_base_version}_Palette_SDK_neat_${sdk_git_branch}_${sdk_git_hash}"
  elxr_version="${platform_version}_release_neat_${sdk_git_branch}_${sdk_git_hash}"
fi

cat > "${output}" <<EOF
SDK Release = ${sdk_release_ref}
SDK Profile = ${sdk_profile}
Platform Version = ${platform_version}
Platform Base = ${platform_base}
Platform Channel = ${platform_channel}
Platform Repository = ${platform_repository}
Requested Pre-release Base = ${requested_pre_release_base}
Neat Core = ${core_status}
Neat Core Requested = ${core_requested}
Neat Core Reason = ${core_reason}
SDK Version = ${sdk_version}
eLXr Version = ${elxr_version}
EOF
