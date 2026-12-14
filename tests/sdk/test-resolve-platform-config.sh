#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RESOLVER="${ROOT_DIR}/scripts/resolve-platform-config.sh"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

tmpdir="$(mktemp -d)"
trap 'rm -rf "${tmpdir}"' EXIT

cat > "${tmpdir}/Packages" <<'EOF'
Package: simaai-palette-modalix
Version: 3.0.0~git202609090314.abcdef0-4040
Architecture: arm64

Package: another-package
Version: 9.9.9
Architecture: arm64

Package: simaai-palette-modalix
Version: 3.0.0~git202609090314.abcdef0-4460
Architecture: arm64

Package: simaai-palette-modalix
Version: 3.0.1~git202609090314.abcdef0-9999
Architecture: arm64
EOF

cat > "${tmpdir}/CurrentPackages" <<'EOF'
Package: simaai-palette-modalix
Version: 3.0.0~git202609090314.abcdef0-4460
Architecture: arm64

Package: simaai-palette-modalix
Version: 3.0.0~git202609090314.abcdef0-4593
Architecture: arm64
EOF
gzip -c "${tmpdir}/CurrentPackages" > "${tmpdir}/CurrentPackages.gz"
if command -v sha256sum >/dev/null 2>&1; then
  current_packages_digest="$(sha256sum "${tmpdir}/CurrentPackages.gz" | awk '{print $1}')"
else
  current_packages_digest="$(shasum -a 256 "${tmpdir}/CurrentPackages.gz" | awk '{print $1}')"
fi
cat > "${tmpdir}/Release" <<EOF
Acquire-By-Hash: yes
SHA256:
 ${current_packages_digest} $(wc -c < "${tmpdir}/CurrentPackages.gz" | tr -d ' ') non-free/binary-arm64/Packages.gz
EOF

cat > "${tmpdir}/curl" <<EOF
#!/usr/bin/env bash
set -euo pipefail
url="\${!#}"
case "\${url}" in
  */Release) cat "${tmpdir}/Release" ;;
  */by-hash/SHA256/${current_packages_digest}) cat "${tmpdir}/CurrentPackages.gz" ;;
  *) echo "unexpected URL: \${url}" >&2; exit 1 ;;
esac
EOF
chmod 755 "${tmpdir}/curl"

cat > "${tmpdir}/dpkg" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
[[ "$1" == "--compare-versions" && "$3" == "gt" ]]
left="${2##*-}"
right="${4##*-}"
(( left > right ))
EOF
chmod 755 "${tmpdir}/dpkg"

run_resolver() {
  PRE_RELEASE_PACKAGES_FILE="${PRE_RELEASE_PACKAGES_FILE-${tmpdir}/Packages}" \
    DPKG_COMMAND="${tmpdir}/dpkg" \
    STABLE_BASE_SDK_VERSION="${STABLE_BASE_SDK_VERSION-3.0.0}" \
    "${RESOLVER}"
}

for protected_ref in main release-3.0 develop codex/test local; do
  stable="$(PRE_RELEASE_BASE='' GITHUB_REF_TYPE=branch GITHUB_REF_NAME="${protected_ref}" run_resolver)"
  grep -Fxq 'sdk_apt_channel=release' <<< "${stable}" || fail "${protected_ref} did not select the stable channel"
  grep -Fxq 'requested_pre_release_base=' <<< "${stable}" || fail "${protected_ref} unexpectedly selected a floating version"
  grep -Fxq 'base_sdk_version=3.0.0' <<< "${stable}" || fail "${protected_ref} stable version was incorrect"
done

# A manifest without elxr_version keeps the older stable-release selection.
python3 - "${ROOT_DIR}/deps/manifest.json" "${tmpdir}/legacy-manifest.json" <<'PY'
import json
import sys
from pathlib import Path

manifest = json.loads(Path(sys.argv[1]).read_text())
manifest.pop("elxr_version", None)
Path(sys.argv[2]).write_text(json.dumps(manifest))
PY
legacy_platform="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["platform-version"])' "${tmpdir}/legacy-manifest.json")"
manifest_stable="$(SDK_DEPS_MANIFEST="${tmpdir}/legacy-manifest.json" STABLE_BASE_SDK_VERSION='' PRE_RELEASE_BASE='' PRE_RELEASE_PACKAGES_FILE=/missing GITHUB_REF_TYPE=branch GITHUB_REF_NAME=develop run_resolver)"
grep -Fxq 'sdk_apt_channel=release' <<< "${manifest_stable}" || fail "legacy manifest did not default to release"
grep -Fxq "base_sdk_version=${legacy_platform}" <<< "${manifest_stable}" || fail "manifest platform version was not selected"
floating="$(PRE_RELEASE_BASE=3.0.0 GITHUB_REF_TYPE=branch GITHUB_REF_NAME=develop run_resolver)"
grep -Fxq 'sdk_apt_channel=daily' <<< "${floating}" || fail "explicit daily channel was not selected"
grep -Fxq 'base_sdk_version=3.0.0~git202609090314.abcdef0-4460' <<< "${floating}" || fail "floating selector did not choose newest version"

tag_stable="$(PRE_RELEASE_BASE='' GITHUB_REF_TYPE=tag GITHUB_REF_NAME=v3.0.0 run_resolver)"
grep -Fxq 'sdk_apt_channel=release' <<< "${tag_stable}" || fail "tag did not select the stable channel"
grep -Fxq 'requested_pre_release_base=' <<< "${tag_stable}" || fail "tag unexpectedly selected a floating version"
grep -Fxq 'base_sdk_version=3.0.0' <<< "${tag_stable}" || fail "tag stable version was incorrect"

by_hash_floating="$(
  PRE_RELEASE_BASE=3.0.0 \
    PRE_RELEASE_PACKAGES_FILE= \
    PRE_RELEASE_RELEASE_URL=https://mirror.test/daily/dists/agate/Release \
    CURL_COMMAND="${tmpdir}/curl" \
    GITHUB_REF_TYPE=branch \
    GITHUB_REF_NAME=develop \
    run_resolver
)"
grep -Fxq 'base_sdk_version=3.0.0~git202609090314.abcdef0-4593' <<< "${by_hash_floating}" || \
  fail "floating selector did not use the current by-hash package index"

by_hash_pinned="$(
  PRE_RELEASE_BASE=3.0.0~git202609090314.abcdef0-4460 \
    PRE_RELEASE_PACKAGES_FILE= \
    PRE_RELEASE_RELEASE_URL=https://mirror.test/daily/dists/agate/Release \
    CURL_COMMAND="${tmpdir}/curl" \
    GITHUB_REF_TYPE=branch \
    GITHUB_REF_NAME=develop \
    run_resolver
)"
grep -Fxq 'base_sdk_version=3.0.0~git202609090314.abcdef0-4460' <<< "${by_hash_pinned}" || \
  fail "exact pre-release selector did not remain pinned"

pinned="$(PRE_RELEASE_BASE=3.0.0~git202609090314.abcdef0-4040 GITHUB_REF_TYPE=branch GITHUB_REF_NAME=main run_resolver)"
grep -Fxq 'base_sdk_version=3.0.0~git202609090314.abcdef0-4040' <<< "${pinned}" || fail "pinned selector changed versions"

for protected_ref in main release-2.1; do
  if PRE_RELEASE_BASE=3.0.0 GITHUB_REF_TYPE=branch GITHUB_REF_NAME="${protected_ref}" run_resolver >"${tmpdir}/out" 2>"${tmpdir}/err"; then
    fail "floating selector was accepted for protected branch ${protected_ref}"
  fi
  grep -Fq 'floating PRE_RELEASE_BASE=3.0.0 is not allowed' "${tmpdir}/err" || fail "protected branch error was unclear"
done

if PRE_RELEASE_BASE=3.0.0 GITHUB_REF_TYPE=tag GITHUB_REF_NAME=v3.0.0 run_resolver >"${tmpdir}/out" 2>"${tmpdir}/err"; then
  fail "floating selector was accepted for a tag"
fi

if PRE_RELEASE_BASE=3.0.0~git202609090314.abcdef0-9999 GITHUB_REF_TYPE=branch GITHUB_REF_NAME=develop run_resolver >"${tmpdir}/out" 2>"${tmpdir}/err"; then
  fail "missing pinned version was accepted"
fi
grep -Fq 'is not present' "${tmpdir}/err" || fail "missing pinned version error was unclear"

if PRE_RELEASE_BASE=latest GITHUB_REF_TYPE=branch GITHUB_REF_NAME=develop run_resolver >"${tmpdir}/out" 2>"${tmpdir}/err"; then
  fail "malformed selector was accepted"
fi

patterns_file="${ROOT_DIR}/config/platform-package-patterns.txt"
grep -Fxq 'simaai-palette-modalix' "${patterns_file}" || fail "Modalix palette is not platform-versioned"
grep -Fxq 'simaai-palette-davinci' "${patterns_file}" || fail "Davinci palette is not platform-versioned"
if grep -Fxq 'simaai-palette-*' "${patterns_file}"; then
  fail "palette wildcard incorrectly forces simaai-palette-upgrade to the platform version"
fi
if grep -Fq '"simaai-palette-*"' "${ROOT_DIR}/scripts/simaai_setup_sdk.py" || \
   grep -Fq '  simaai-palette-*' "${ROOT_DIR}/scripts/validate-sysroot-package-versions.sh"; then
  fail "fallback platform patterns still classify simaai-palette-upgrade as platform-versioned"
fi

apt_config_script="${ROOT_DIR}/scripts/configure-apt-repos.sh"
grep -Fq 'sdk_fallback_repository="https://repo.sima.ai/elxr/deb/release"' "${apt_config_script}" || \
  fail "pre-release APT configuration does not retain the release repository fallback"
grep -Fq 'sdk_fallback_origin="repo.sima.ai"' "${apt_config_script}" || \
  fail "release fallback APT origin is not the repository hostname"
grep -Fq 'deb [trusted=yes] ${sdk_fallback_repository} bookworm non-free' "${apt_config_script}" || \
  fail "release fallback is not written to the APT source list"

# Exercise source generation without writing to the host's /etc/apt.
apt_root="${tmpdir}/apt"
mkdir -p "${apt_root}/sources.list.d" "${apt_root}/preferences.d" "${apt_root}/trusted.gpg.d" "${tmpdir}/bin"
# Stub only key retrieval/conversion; exercise the actual source-generation code.
cat > "${tmpdir}/bin/wget" <<'SH'
#!/usr/bin/env bash
printf '%s' 'test-signing-key'
SH
cat > "${tmpdir}/bin/gpg" <<'SH'
#!/usr/bin/env bash
cat
SH
# The snapshot archive redirects a dated directory to the snapshot current then.
# The newest debian-security snapshot is listed before its files are served, as
# the real archive does, so the snapshot before it must be the one recorded.
cat > "${tmpdir}/bin/curl" <<SH
#!/usr/bin/env bash
echo call >> "${tmpdir}/curl-calls"
case "\${@: -1}" in
  */20261117T151500Z/dists/*) exit 22 ;;
  */dists/*) ;;
  */archive/debian/*) printf 'https://snapshot.debian.org/archive/debian/20261117T143434Z/' ;;
  */20261117T151459Z/) printf 'https://snapshot.debian.org/archive/debian-security/20261117T150737Z/' ;;
  *) printf 'https://snapshot.debian.org/archive/debian-security/20261117T151500Z/' ;;
esac
SH
chmod +x "${tmpdir}/bin/wget" "${tmpdir}/bin/gpg" "${tmpdir}/bin/curl"
sed -e "s|/etc/apt|${apt_root}|g" \
    -e "s|/usr/local/share/sima-sdk/debian-snapshot|${tmpdir}/debian-snapshot|g" \
    "${apt_config_script}" > "${tmpdir}/configure-apt-repos.sh"
debian_options='arch=arm64 signed-by=/usr/share/keyrings/debian-archive-keyring.gpg check-valid-until=no'
for channel in release pre-release daily release; do
  PATH="${tmpdir}/bin:${PATH}" SDK_APT_CHANNEL="${channel}" bash "${tmpdir}/configure-apt-repos.sh" 3.0.0 "${patterns_file}"
  grep -Fq 'trixie main' "${apt_root}/sources.list.d/debian-target.list" || fail "${channel} 3.0 did not select Trixie"
  grep -Fq ' agate non-free' "${apt_root}/sources.list.d/elxr.list" || fail "${channel} 3.0 did not select Agate"
  if [[ "${channel}" == release ]]; then
    grep -Fxq "deb [arch=arm64 signed-by=${apt_root}/trusted.gpg.d/simaai.gpg] https://repo.sima.ai/elxr/deb/release agate non-free" "${apt_root}/sources.list.d/elxr.list" || fail "official Agate source is not signed"
    [[ -s "${apt_root}/trusted.gpg.d/simaai.gpg" ]] || fail "SiMa key was not installed"
    if grep -Fq trusted=yes "${apt_root}/sources.list.d/elxr.list"; then
      fail "official source bypasses signature verification"
    fi
    # A release sysroot is frozen, so its Debian sources are frozen with it. The
    # second release pass reuses the recorded snapshots and resolves nothing.
    [[ "$(wc -l < "${tmpdir}/curl-calls")" == 7 ]] || fail "release 3.0 resolved the Debian snapshots again"
    diff -u - "${apt_root}/sources.list.d/debian-target.list" <<EOF || fail "release 3.0 does not read the recorded Debian snapshots"
deb [${debian_options}] https://snapshot.debian.org/archive/debian/20261117T143434Z trixie main
deb [${debian_options}] https://snapshot.debian.org/archive/debian/20261117T143434Z trixie-updates main
deb [${debian_options}] https://snapshot.debian.org/archive/debian-security/20261117T150737Z trixie-security main
EOF
  elif grep -Fq snapshot.debian.org "${apt_root}/sources.list.d/debian-target.list"; then
    fail "${channel} 3.0 does not follow the live Debian archive"
  fi
  if grep -Rq bookworm "${apt_root}"; then
    fail "${channel} 3.0 configured a Bookworm source"
  fi
done

for apt_script in \
  "${apt_config_script}" \
  "${ROOT_DIR}/scripts/install-sysroot-overlay.sh" \
  "${ROOT_DIR}/scripts/setup-sdk-sysroot.sh" \
  "${ROOT_DIR}/scripts/sysroot.sh"; do
  if grep -Fq 'repo.sima.ai/elxr"' "${apt_script}"; then
    fail "APT origin includes a URL path instead of only the hostname in ${apt_script}"
  fi
done

docker_workflow="${ROOT_DIR}/.github/workflows/docker-build.yml"
grep -Fq 'pre_release_base:' "${docker_workflow}" || \
  fail "manual workflow dispatch does not expose a pre-release selector"
grep -Fxq "          PRE_RELEASE_BASE: \${{ inputs.pre_release_base }}" "${docker_workflow}" || \
  fail "workflow must pass the manual selector through without a default; the manifest selects the platform"
if grep -Eq '~git[0-9]{12}\.[0-9a-f]+-[0-9]+|~pre[0-9]+' "${docker_workflow}"; then
  fail "workflow hard-codes a platform build; select it with elxr_version in deps/manifest.json"
fi
if grep -Fq "inputs.pre_release_base || '3.0.0'" "${docker_workflow}" || \
   grep -Fq 'vars.PRE_RELEASE_BASE' "${docker_workflow}"; then
  fail "workflow duplicates the manifest platform selector"
fi

cat > "${tmpdir}/DailyPackages" <<'EOF'
Package: simaai-palette-modalix
Version: 3.0.0~git202609090513.9e68a68-1218
Architecture: all
EOF
pinned_daily="$(PRE_RELEASE_BASE=3.0.0~git202609090513.9e68a68-1218 PRE_RELEASE_PACKAGES_FILE="${tmpdir}/DailyPackages" GITHUB_REF_TYPE=branch GITHUB_REF_NAME=3.0.0-prep run_resolver)"
grep -Fxq 'sdk_apt_channel=daily' <<< "${pinned_daily}" || fail "daily channel not selected"
grep -Fxq 'base_sdk_version=3.0.0~git202609090513.9e68a68-1218' <<< "${pinned_daily}" || fail "daily version changed"

echo "platform config resolver tests passed"

cat > "${tmpdir}/MasterPackages" <<'EOF'
Package: simaai-palette-modalix
Version: 3.0.0~pre2254
Architecture: all
EOF
master="$(PRE_RELEASE_PACKAGES_FILE="${tmpdir}/MasterPackages" PRE_RELEASE_BASE='3.0.0~pre2254' GITHUB_REF_TYPE=branch GITHUB_REF_NAME=develop run_resolver)"
grep -Fxq 'sdk_apt_channel=pre-release' <<< "${master}" || fail 'Master did not select pre-release'
grep -Fxq 'base_sdk_version=3.0.0~pre2254' <<< "${master}" || fail 'Master version was not pinned'

# --- Manifest mode: elxr_version (plus an optional official pin) selects the
# platform through the shared resolver. FAKE_RESOLVER stands in for it offline.
FAKE_RESOLVER="${ROOT_DIR}/tests/sdk/fake-resolve-sysroot.py"

write_manifest() {
  local destination="$1" firmware="$2" pin="${3:-}"
  python3 - "${ROOT_DIR}/deps/manifest.json" "${destination}" "${firmware}" "${pin}" <<'PY'
import json
import sys
from pathlib import Path

manifest = json.loads(Path(sys.argv[1]).read_text())
firmware, pin = sys.argv[3], sys.argv[4]
manifest["elxr_version"] = firmware
manifest["platform-version"] = firmware.split("_", 1)[0]
sdk = dict(manifest.get("sdk") or {})
sdk.pop("sysroot-version", None)
if pin:
    sdk["sysroot-version"] = pin
if sdk:
    manifest["sdk"] = sdk
else:
    manifest.pop("sdk", None)
Path(sys.argv[2]).write_text(json.dumps(manifest))
PY
}

run_manifest() {
  env -u STABLE_BASE_SDK_VERSION -u PRE_RELEASE_BASE \
    SDK_SYSROOT_RESOLVER="${FAKE_RESOLVER}" GITHUB_REF_TYPE="${GITHUB_REF_TYPE:-branch}" \
    GITHUB_REF_NAME="${GITHUB_REF_NAME:-3.1.0-prep}" "$@" "${RESOLVER}"
}

assert_manifest_selection() {
  local manifest="$1" label="$2" output channel version firmware
  output="$(SDK_DEPS_MANIFEST="${manifest}" run_manifest)" || fail "${label}: manifest resolution failed"
  read -r channel version firmware < <(python3 "${FAKE_RESOLVER}" --manifest "${manifest}" --receipt /dev/null --expect)
  grep -Fxq "sdk_apt_channel=${channel}" <<< "${output}" || fail "${label}: channel was not ${channel}"
  grep -Fxq "base_sdk_version=${version}" <<< "${output}" || fail "${label}: version was not ${version}"
  grep -Fxq "elxr_version=${firmware}" <<< "${output}" || fail "${label}: elxr_version was not reported"
  grep -Fxq 'requested_pre_release_base=' <<< "${output}" || fail "${label}: manifest mode reported an override"
}

# The committed manifest, whatever build it currently selects.
assert_manifest_selection "${ROOT_DIR}/deps/manifest.json" "committed manifest"

write_manifest "${tmpdir}/daily.json" 3.1.0_develop_B4242
assert_manifest_selection "${tmpdir}/daily.json" "daily build"
write_manifest "${tmpdir}/pre-release.json" 3.1.0_master_B4242
assert_manifest_selection "${tmpdir}/pre-release.json" "pre-release build"
write_manifest "${tmpdir}/official.json" 3.0.1_master_B2796 3.0.1
assert_manifest_selection "${tmpdir}/official.json" "official release"
grep -Fxq 'sdk_apt_channel=release' <<< "$(SDK_DEPS_MANIFEST="${tmpdir}/official.json" run_manifest)" || \
  fail "official pin did not select the release channel"

# Tags follow the manifest; an override on a tag is refused.
tag_manifest="$(SDK_DEPS_MANIFEST="${tmpdir}/daily.json" GITHUB_REF_TYPE=tag GITHUB_REF_NAME=v3.1.0_weekly_B4242 run_manifest)"
grep -Fxq 'elxr_version=3.1.0_develop_B4242' <<< "${tag_manifest}" || fail "tag did not use the manifest selection"
if SDK_DEPS_MANIFEST="${tmpdir}/daily.json" GITHUB_REF_TYPE=tag GITHUB_REF_NAME=v3.1.0_weekly_B4242 \
    run_manifest env PRE_RELEASE_BASE=3.1.0~git000000000000.0000000-4243 >"${tmpdir}/out" 2>"${tmpdir}/err"; then
  fail "a platform override was accepted for a tag"
fi
grep -Fq 'is not allowed for tag' "${tmpdir}/err" || fail "tag override error was unclear"

# A selection the resolver refuses stops the build.
python3 - "${tmpdir}/daily.json" "${tmpdir}/bad.json" <<'PY'
import json
import sys
from pathlib import Path

manifest = json.loads(Path(sys.argv[1]).read_text())
manifest["platform-version"] = "3.0.1"
Path(sys.argv[2]).write_text(json.dumps(manifest))
PY
if SDK_DEPS_MANIFEST="${tmpdir}/bad.json" run_manifest >"${tmpdir}/out" 2>"${tmpdir}/err"; then
  fail "a manifest the resolver refuses was accepted"
fi
grep -Fq 'shared sysroot resolver refused' "${tmpdir}/err" || fail "resolver refusal was unclear"

# Without SDK_SYSROOT_RESOLVER the pinned shared resolver is downloaded and
# must match the SHA256 in deps/shared-tooling.json.
cp "${FAKE_RESOLVER}" "${tmpdir}/served-resolver.py"
if command -v sha256sum >/dev/null 2>&1; then
  served_digest="$(sha256sum "${tmpdir}/served-resolver.py" | awk '{print $1}')"
else
  served_digest="$(shasum -a 256 "${tmpdir}/served-resolver.py" | awk '{print $1}')"
fi
cat > "${tmpdir}/resolver-curl" <<EOF
#!/usr/bin/env bash
set -euo pipefail
url="\${!#}"
[[ "\${url}" == https://raw.githubusercontent.com/sima-neat/.github/0123456789abcdef0123456789abcdef01234567/scripts/resolve_sysroot.py ]] || { echo "unexpected URL: \${url}" >&2; exit 1; }
cat "${tmpdir}/served-resolver.py"
EOF
chmod 755 "${tmpdir}/resolver-curl"
write_tooling() {
  printf '{"repository": "sima-neat/.github", "commit": "0123456789abcdef0123456789abcdef01234567", "resolve_sysroot_sha256": "%s"}\n' "$1" > "${tmpdir}/shared-tooling.json"
}
run_pinned() {
  env -u STABLE_BASE_SDK_VERSION -u PRE_RELEASE_BASE -u SDK_SYSROOT_RESOLVER \
    SDK_DEPS_MANIFEST="${tmpdir}/daily.json" SDK_SHARED_TOOLING="${tmpdir}/shared-tooling.json" \
    CURL_COMMAND="${tmpdir}/resolver-curl" GITHUB_REF_TYPE=branch GITHUB_REF_NAME=3.1.0-prep "${RESOLVER}"
}
write_tooling "${served_digest}"
grep -Fxq 'elxr_version=3.1.0_develop_B4242' <<< "$(run_pinned)" || fail "pinned shared resolver was not used"
write_tooling "$(printf '0%.0s' {1..64})"
if run_pinned >"${tmpdir}/out" 2>"${tmpdir}/err"; then
  fail "a shared resolver with the wrong SHA256 was used"
fi
grep -Fq 'differs from pinned' "${tmpdir}/err" || fail "shared resolver digest error was unclear"

echo "manifest platform selection tests passed"
