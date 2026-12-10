#!/usr/bin/env bash

set -euo pipefail

pre_release_base="${PRE_RELEASE_BASE:-}"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
manifest_path="${SDK_DEPS_MANIFEST:-${script_dir}/../deps/manifest.json}"
stable_base_sdk_version="${STABLE_BASE_SDK_VERSION:-}"
explicit_stable_base_sdk_version="${stable_base_sdk_version}"
shared_tooling_path="${SDK_SHARED_TOOLING:-${script_dir}/../deps/shared-tooling.json}"
sysroot_resolver="${SDK_SYSROOT_RESOLVER:-}"
github_ref_type="${GITHUB_REF_TYPE:-branch}"
github_ref_name="${GITHUB_REF_NAME:-local}"
release_url="${PRE_RELEASE_RELEASE_URL:-}"
packages_url="${PRE_RELEASE_PACKAGES_URL:-}"
packages_path="${PRE_RELEASE_PACKAGES_PATH:-non-free/binary-arm64/Packages.gz}"
anchor_package="${PRE_RELEASE_ANCHOR_PACKAGE:-simaai-palette-modalix}"
dpkg_command="${DPKG_COMMAND:-dpkg}"
curl_command="${CURL_COMMAND:-curl}"

if [[ -z "${stable_base_sdk_version}" ]]; then
  command -v python3 >/dev/null 2>&1 || {
    echo "resolve-platform-config: python3 is required to read ${manifest_path}" >&2
    exit 1
  }
  stable_base_sdk_version="$(
    python3 - "${manifest_path}" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as manifest_file:
    value = json.load(manifest_file).get("platform-version", "")
if not value:
    raise SystemExit("deps manifest does not define platform-version")
print(value)
PY
  )"
fi

die() {
  echo "resolve-platform-config: $*" >&2
  exit 1
}

emit() {
  local channel="$1"
  local requested="$2"
  local resolved="$3"
  local firmware="${4:-}"

  printf 'sdk_apt_channel=%s\n' "${channel}"
  printf 'requested_pre_release_base=%s\n' "${requested}"
  printf 'base_sdk_version=%s\n' "${resolved}"
  printf 'elxr_version=%s\n' "${firmware}"
}

manifest_firmware() {
  python3 - "${manifest_path}" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as manifest_file:
    value = json.load(manifest_file).get("elxr_version")
print(value if isinstance(value, str) else "")
PY
}

# Download the shared sima-neat/.github resolver at the commit pinned in
# deps/shared-tooling.json and refuse it unless its SHA256 matches.
fetch_shared_resolver() {
  local destination="$1"
  local fields repository commit expected actual
  fields="$(python3 - "${shared_tooling_path}" <<'PY'
import json
import re
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
repository, commit, digest = data.get("repository"), data.get("commit"), data.get("resolve_sysroot_sha256")
if (not isinstance(repository, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
        or not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit)
        or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
    raise SystemExit("shared tooling pin must name a repository, a full commit and a SHA256")
print(repository, commit, digest)
PY
  )" || die "invalid shared tooling pin in ${shared_tooling_path}"
  read -r repository commit expected <<< "${fields}"
  "${curl_command}" -fsSL --retry 4 --retry-all-errors \
    "https://raw.githubusercontent.com/${repository}/${commit}/scripts/resolve_sysroot.py" > "${destination}" || \
    die "could not download the shared sysroot resolver from ${repository}@${commit}"
  if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "${destination}" | awk '{print $1}')"
  else
    actual="$(shasum -a 256 "${destination}" | awk '{print $1}')"
  fi
  [[ "${actual}" == "${expected}" ]] || \
    die "shared sysroot resolver SHA256 ${actual} differs from pinned ${expected}"
}

# The manifest's elxr_version (plus an optional official sdk.sysroot-version
# pin) is the whole platform selection. The shared resolver turns it into the
# apt channel and exact platform version, for daily, pre-release and official.
resolve_from_manifest() {
  local firmware="$1"
  local workdir receipt fields channel version
  workdir="$(mktemp -d)"
  receipt="${workdir}/receipt.json"
  if [[ -z "${sysroot_resolver}" ]]; then
    sysroot_resolver="${workdir}/resolve_sysroot.py"
    fetch_shared_resolver "${sysroot_resolver}"
  fi
  if ! python3 -I "${sysroot_resolver}" --manifest "${manifest_path}" --receipt "${receipt}" >/dev/null; then
    rm -rf "${workdir}"
    die "shared sysroot resolver refused ${manifest_path} (elxr_version ${firmware})"
  fi
  if ! fields="$(python3 - "${receipt}" "${firmware}" <<'PY'
import json
import sys

receipt = json.load(open(sys.argv[1], encoding="utf-8"))
channel, version = receipt.get("channel"), receipt.get("sysroot_version")
if receipt.get("elxr_version") != sys.argv[2]:
    raise SystemExit("resolver receipt names a different elxr_version")
if channel not in ("daily", "pre-release", "release") or not isinstance(version, str) or not version:
    raise SystemExit("resolver receipt has no usable channel and sysroot_version")
print(channel, version)
PY
  )"; then
    rm -rf "${workdir}"
    die "unusable shared resolver receipt for ${firmware}"
  fi
  rm -rf "${workdir}"
  read -r channel version <<< "${fields}"
  emit "${channel}" "" "${version}" "${firmware}"
}

is_protected_ref() {
  [[ "${github_ref_type}" == "tag" || \
     "${github_ref_name}" == "main" || \
     "${github_ref_name}" == release-* ]]
}

if [[ -n "${pre_release_base}" && "${github_ref_type}" == tag ]]; then
  die "PRE_RELEASE_BASE=${pre_release_base} is not allowed for tag ${github_ref_name}; tagged SDKs use the platform selected in deps/manifest.json"
fi

if [[ -z "${pre_release_base}" && -z "${explicit_stable_base_sdk_version}" ]]; then
  firmware="$(manifest_firmware)" || die "could not read elxr_version from ${manifest_path}"
  if [[ -n "${firmware}" ]]; then
    resolve_from_manifest "${firmware}"
    exit 0
  fi
fi

if [[ -z "${pre_release_base}" ]]; then
  # Manifests without elxr_version keep the older stable-release selection.
  emit release "" "${stable_base_sdk_version}"
  exit 0
fi

case "${pre_release_base}" in
  *[!0-9.~a-zA-Z-]*)
    die "invalid PRE_RELEASE_BASE: ${pre_release_base}"
    ;;
esac

if [[ "${pre_release_base}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  selector_type="floating"
  platform_base="${pre_release_base}"
elif [[ "${pre_release_base}" =~ ^([0-9]+\.[0-9]+\.[0-9]+)~(pre[0-9]+|git[0-9]{12}\.[0-9a-f]+-[0-9]+)$ ]]; then
  selector_type="pinned"
  platform_base="${BASH_REMATCH[1]}"
else
  die "PRE_RELEASE_BASE must be X.Y.Z, X.Y.Z~preN, or X.Y.Z~gitTIMESTAMP.COMMIT-BUILD: ${pre_release_base}"
fi

if [[ "${selector_type}" == "floating" ]] && is_protected_ref; then
  die "floating PRE_RELEASE_BASE=${pre_release_base} is not allowed for ${github_ref_type} ${github_ref_name}; pin an exact platform revision"
fi

channel=pre-release
version_suffix=pre
if [[ "${platform_base}" == 3.* ]]; then
  channel=daily
  version_suffix=git
  if [[ "${pre_release_base}" == *~pre* ]]; then
    channel=pre-release
    version_suffix=pre
  fi
  release_url="${release_url:-https://debian.neat.sima.ai/${channel}/dists/agate/Release}"
else
  release_url="${release_url:-https://debian.neat.sima.ai/pre-release/dists/bookworm/Release}"
fi

tmpdir="$(mktemp -d)"
trap 'rm -rf "${tmpdir}"' EXIT
packages_file="${tmpdir}/Packages"

if [[ -n "${PRE_RELEASE_PACKAGES_FILE:-}" ]]; then
  [[ -r "${PRE_RELEASE_PACKAGES_FILE}" ]] || die "Packages fixture is not readable: ${PRE_RELEASE_PACKAGES_FILE}"
  cp "${PRE_RELEASE_PACKAGES_FILE}" "${packages_file}"
else
  command -v "${curl_command}" >/dev/null 2>&1 || die "curl is required to query the pre-release mirror"
  command -v gzip >/dev/null 2>&1 || die "gzip is required to read the pre-release package index"
  if [[ -z "${packages_url}" ]]; then
    release_file="${tmpdir}/Release"
    "${curl_command}" -fsSL --retry 4 --retry-all-errors "${release_url}" > "${release_file}"
    packages_digest="$(
      awk -v wanted="${packages_path}" '
        $0 == "SHA256:" { in_sha256 = 1; next }
        in_sha256 && $0 !~ /^ / { in_sha256 = 0 }
        in_sha256 && $3 == wanted { print $1; exit }
      ' "${release_file}"
    )"
    [[ "${packages_digest}" =~ ^[0-9a-fA-F]{64}$ ]] || \
      die "Release does not contain a valid SHA256 for ${packages_path}"
    packages_url="${release_url%/*}/${packages_path%/*}/by-hash/SHA256/${packages_digest}"
  fi
  "${curl_command}" -fsSL --retry 4 --retry-all-errors "${packages_url}" | gzip -dc > "${packages_file}"
fi

resolved=""
candidate_count=0
use_dpkg=0
if [[ "${selector_type}" == "floating" ]] && command -v "${dpkg_command}" >/dev/null 2>&1; then
  use_dpkg=1
fi
while IFS= read -r candidate; do
  candidate_count=$((candidate_count + 1))
  if [[ "${selector_type}" == "pinned" ]]; then
    if [[ "${candidate}" == "${pre_release_base}" ]]; then
      resolved="${candidate}"
    fi
  else
    [[ "${candidate}" == "${platform_base}"~"${version_suffix}"* ]] || continue
    candidate_is_newer=0
    if [[ -z "${resolved}" ]]; then
      candidate_is_newer=1
    elif [[ "${use_dpkg}" == "1" ]]; then
      if "${dpkg_command}" --compare-versions "${candidate}" gt "${resolved}"; then
        candidate_is_newer=1
      fi
    elif [[ "${version_suffix}" == git ]]; then
      die "dpkg is required to compare daily Debian versions"
    elif (( 10#${candidate##*~pre} > 10#${resolved##*~pre} )); then
      # All accepted floating candidates share X.Y.Z~preN. Numeric N ordering
      # is equivalent to Debian ordering for this deliberately narrow format.
      candidate_is_newer=1
    fi
    if [[ "${candidate_is_newer}" == "1" ]]; then
      resolved="${candidate}"
    fi
  fi
done < <(
  awk -v package="${anchor_package}" '
    $1 == "Package:" { current_package = $2 }
    $1 == "Version:" && current_package == package { print $2 }
  ' "${packages_file}" | awk '!seen[$0]++'
)

[[ "${candidate_count}" -gt 0 ]] || die "no versions found for anchor package ${anchor_package}"

if [[ "${selector_type}" == "pinned" ]]; then
  [[ -n "${resolved}" ]] || die "pinned version ${pre_release_base} is not present for ${anchor_package}"
else
  [[ -n "${resolved}" ]] || die "no ${platform_base}~${version_suffix}* version found for ${anchor_package}"
fi

emit "${channel}" "${pre_release_base}" "${resolved}"
