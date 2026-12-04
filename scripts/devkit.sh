#!/usr/bin/env bash
# Sourceable helper for configuring DevKit NFS client mount to host workspace.

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  echo "Use: source devkit.sh [devkit-ip|$DEVKIT_SYNC_DEVKIT_IP] [devkit-user=sima] [devkit-port=22]" >&2
  exit 2
fi

if [[ "${DEVKIT_SH_FUNCTIONS_ONLY:-0}" != "1" && -z "${1:-}" && -z "${DEVKIT_SYNC_DEVKIT_IP:-}" ]]; then
  echo "Usage: source devkit.sh [devkit-ip|$DEVKIT_SYNC_DEVKIT_IP] [devkit-user=sima] [devkit-port=22]" >&2
  return 2
fi

sdk_release_value() {
  local key="$1"
  local sdk_release="${2:-${SDK_RELEASE_FILE:-/etc/sdk-release}}"

  [[ -r "${sdk_release}" ]] || return 1
  awk -F= -v key="${key}" '
    $1 ~ "^[[:space:]]*" key "[[:space:]]*$" {
      value = $2
      sub(/^[[:space:]]+/, "", value)
      sub(/[[:space:]]+$/, "", value)
      print value
      exit
    }
  ' "${sdk_release}"
}

sdk_bundles_neat_core() {
  local sdk_release="${1:-${SDK_RELEASE_FILE:-/etc/sdk-release}}"
  local sdk_profile=""
  local core_status=""

  sdk_profile="$(sdk_release_value "SDK Profile" "${sdk_release}" 2>/dev/null || true)"
  core_status="$(sdk_release_value "Neat Core" "${sdk_release}" 2>/dev/null || true)"

  if [[ "${sdk_profile}" == "platform-cross" || "${core_status}" == "not bundled" ]]; then
    return 1
  fi
  return 0
}

check_remote_passwordless_sudo() {
  local user="$1"
  local ip="$2"
  local port="$3"
  local probe_timeout="${4:-20}"
  local attempt=""
  local status=0
  local reason=""

  for attempt in 1 2; do
    status=0
    timeout --foreground "${probe_timeout}" ssh -T -n -p "${port}" -o BatchMode=yes -o ConnectTimeout=8 "${user}@${ip}" "sudo -n true" >/dev/null 2>&1 || status=$?
    case "${status}" in
      0) return 0 ;;
      124) reason="timed out after ${probe_timeout}s" ;;
      125) return 2 ;;
      255) reason="failed to connect over SSH" ;;
      *) return 1 ;;
    esac
    echo "Passwordless sudo check on ${user}@${ip} ${reason} (attempt ${attempt}/2)." >&2
  done
  return 2
}

# Return 1 only when the helper is absent. SSH/status errors must never fall
# through to the unmanaged path that offers to change sudoers.
check_remote_kerrigan_nfs() {
  local user="$1" ip="$2" port="$3" status=0 attempt="" reason=""
  for attempt in 1 2; do
    status=0
    timeout --foreground 20 ssh -T -n -p "${port}" -o BatchMode=yes -o ConnectTimeout=8 \
      "${user}@${ip}" 'helper=/usr/local/sbin/kerrigan-sdk-nfs; if [ ! -e "$helper" ] && [ ! -L "$helper" ]; then exit 44; fi; test -f "$helper" && test -x "$helper" || exit 45' || status=$?
    case "${status}" in
      0) return 0 ;;
      44) return 1 ;;
      45)
        echo "DevKit ${user}@${ip}:${port} appears Kerrigan-managed: /usr/local/sbin/kerrigan-sdk-nfs is present but is not an executable file (it may be a broken symlink)." >&2
        echo "Ask the Kerrigan administrator to repair it, or properly remove the Kerrigan configuration if this device is no longer managed. Setup stopped without granting unrestricted sudo." >&2
        return 2 ;;
      124) reason="timed out after 20s" ;;
      255) reason="failed to connect over SSH" ;;
      *)
        echo "Kerrigan NFS detection on ${user}@${ip}:${port} failed with exit status ${status}. Check the local timeout/SSH tools and the remote shell, then rerun setup; device permissions were left unchanged." >&2
        return 2 ;;
    esac
    echo "Kerrigan NFS detection on ${user}@${ip}:${port} ${reason} (attempt ${attempt}/2)." >&2
  done
  echo "Could not determine whether the DevKit is Kerrigan-managed after 2 attempts. Check SSH connectivity and rerun setup; no fallback to unrestricted sudo was attempted." >&2
  return 2
}

mount_kerrigan_sdk_workspace() {
  local user="$1" ip="$2" port="$3" host="$4" export_path="$5" version="$6"
  local remote_command
  printf -v remote_command 'bash -s -- %q %q' "${host}:${export_path}" "${version}"
  timeout --foreground 50 ssh -T -p "${port}" -o BatchMode=yes -o ConnectTimeout=8 \
    "${user}@${ip}" "${remote_command}" <<'KERRIGAN_NFS'
set -euo pipefail
source="$1"
version="$2"
helper=/usr/local/sbin/kerrigan-sdk-nfs
# A control-plane SDK connection owns its persistent mount independently of the
# session-scoped CloudEx helper. Read only fstab; its connection journal is root-only.
reuse_status=0
python3 - "$source" <<'KERRIGAN_REUSE' || reuse_status=$?
import os
import re
import stat
import subprocess
import sys


def inspection_error(message):
    print("Kerrigan workspace inspection failed: " + message, file=sys.stderr)
    sys.exit(73)


expected = sys.argv[1]
try:
    info = os.lstat("/etc/fstab")
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        inspection_error("/etc/fstab must be a root-owned regular file without group/world write access")
    with open("/etc/fstab", encoding="utf-8") as stream:
        lines = stream.read().splitlines()
except (OSError, UnicodeError):
    inspection_error("cannot read or verify /etc/fstab")

owned = False
for marker, entry in zip(lines, lines[1:]):
    if re.fullmatch(r"# kerrigan-sdk:[A-Za-z0-9_.:-]{1,128}", marker):
        fields = entry.split()
        if len(fields) >= 4 and fields[:2] == [expected, "/workspace"] and fields[2] in {"nfs", "nfs4"}:
            owned = True
if not owned:
    sys.exit(10)  # CloudEx or a mismatched control-plane export: keep the helper path.

# Trigger x-systemd.automount only for the matching control-plane export. Do not
# touch a potentially offline CloudEx share before its helper can inspect it.
# Traverse into the directory: stat of /workspace itself does not trigger autofs.
try:
    probe = subprocess.Popen(["stat", "--format=%F", "--", "/workspace/."],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        probe_status = probe.wait(timeout=8)
    except subprocess.TimeoutExpired:
        probe.kill()
        try:
            probe.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass  # Do not wait indefinitely on an unkillable hard-NFS kernel task.
        inspection_error("access to /workspace timed out")
    if probe_status:
        inspection_error("cannot access /workspace")
    # Read the whole table, then select /workspace below. A filtered findmnt
    # returns 1 both for no matches and for errors, obscuring inspection failures.
    result = subprocess.run(["findmnt", "-rn", "--nocanonicalize",
                             "-o", "TARGET,SOURCE,FSTYPE"],
                            capture_output=True, text=True, timeout=5)
except (OSError, subprocess.TimeoutExpired):
    inspection_error("cannot inspect the /workspace mount")
if result.returncode:
    inspection_error("findmnt failed")
rows = [line.split() for line in result.stdout.splitlines() if line.strip()]
if any(len(row) != 3 for row in rows):
    inspection_error("unexpected findmnt output")
# autofs and nfs4 can be stacked at the same mount point after a reboot.
nfs = [row for row in rows if row[0] == "/workspace" and row[2] in {"nfs", "nfs4"}]
if len(nfs) != 1 or nfs[0][1] != expected:
    sys.exit(10)
KERRIGAN_REUSE
case "$reuse_status" in
  0)
    printf 'Reusing Kerrigan control-plane NFS workspace %s at /workspace.\n' "$source"
    exit 0 ;;
  10) ;; # No matching owned NFS mount. Only the helper may create a new mount.
  *) exit "$reuse_status" ;;
esac
# Check the helper contract before mounting; older controllers use another path.
sudo -n "$helper" status | python3 -c '
import json,sys
s=json.load(sys.stdin)
if s.get("mount_point") != "/workspace":
    sys.exit("Kerrigan NFS helper needs an update to support /workspace; ask the Kerrigan administrator.")
'
sudo -n "$helper" mount --source "$source" --version "$version"
sudo -n "$helper" status | python3 -c '
import json,sys
s=json.load(sys.stdin); m=s.get("mount") or {}
if not (s.get("managed") is True and s.get("mount_point") == "/workspace"
        and m.get("target") == "/workspace" and m.get("source") == sys.argv[1]
        and m.get("fstype") in ("nfs", "nfs4")):
    sys.exit("Kerrigan NFS mount verification failed")
' "$source"
KERRIGAN_NFS
}

sdk_platform_version_from_release_file() {
  local sdk_release="$1"
  local platform_version=""

  # DISTRO_VERSION identifies the platform release, not its package build.
  # Both full and platform-cross SDKs record that identity in Platform Base.
  platform_version="$(sdk_release_value "Platform Base" "${sdk_release}" 2>/dev/null || true)"

  if [[ -z "${platform_version}" ]]; then
    platform_version="$(sdk_release_value "Platform Version" "${sdk_release}" 2>/dev/null || true)"
  fi

  if [[ -n "${platform_version}" ]]; then
    printf "%s\n" "${platform_version}"
    return 0
  fi

  platform_version="$(
    grep -E '^[[:space:]]*eLXr Version[[:space:]]*=' "${sdk_release}" \
      | grep -Eo '[0-9]+([.][0-9]+){2}' \
      | head -n1 || true
  )"

  if [[ -n "${platform_version}" ]]; then
    printf "%s\n" "${platform_version}"
    return 0
  fi

  grep -Eo '[0-9]+([.][0-9]+){2}' "${sdk_release}" | head -n1 || true
}

check_devkit_sdk_version_compatibility() {
  local user="$1"
  local ip="$2"
  local port="$3"
  local sdk_release="/etc/sdk-release"
  local devkit_distro_version=""
  local sdk_expected_version=""
  local c_warn="" c_reset=""

  if [[ -t 2 ]]; then
    c_warn=$'\033[1;31m'
    c_reset=$'\033[0m'
  fi

  echo "Checking DevKit/SDK version compatibility..."

  if [[ ! -r "${sdk_release}" ]]; then
    printf "%bERROR:%b SDK release file not found or unreadable: %s\n" "${c_warn}" "${c_reset}" "${sdk_release}" >&2
    printf "Use an SDK image that includes /etc/sdk-release before connecting a DevKit.\n" >&2
    return 1
  fi

  devkit_distro_version="$(
    ssh -T -p "${port}" -o BatchMode=yes -o ConnectTimeout=8 "${user}@${ip}" sh -s 2>/dev/null <<'EOS'
if [ ! -r /etc/buildinfo ]; then
  exit 2
fi
awk -F= '
  /^[[:space:]]*DISTRO_VERSION[[:space:]]*=/ {
    gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2)
    print $2
    exit
  }
' /etc/buildinfo
EOS
  )"

  if [[ -z "${devkit_distro_version}" ]]; then
    printf "%bERROR:%b Could not read DISTRO_VERSION from DevKit /etc/buildinfo.\n" "${c_warn}" "${c_reset}" >&2
    printf "Update your DevKit to a build that exposes /etc/buildinfo with DISTRO_VERSION, then reconnect.\n" >&2
    return 1
  fi

  sdk_expected_version="$(sdk_platform_version_from_release_file "${sdk_release}")"
  if [[ -z "${sdk_expected_version}" ]]; then
    {
      printf "%bERROR:%b Could not determine SDK platform compatibility version from %s.\n" "${c_warn}" "${c_reset}" "${sdk_release}"
      sed 's/^/    /' "${sdk_release}"
      printf "\nUse an SDK image that includes Platform Version in %s, then reconnect.\n" "${sdk_release}"
    } >&2
    return 1
  fi

  if [[ "${devkit_distro_version}" == "${sdk_expected_version}" ]]; then
    echo "DevKit DISTRO_VERSION ${devkit_distro_version} is compatible with SDK platform ${sdk_expected_version}."
    return 0
  fi

  {
    printf "%bERROR: DevKit/SDK version mismatch.\n" "${c_warn}"
    printf "  DevKit DISTRO_VERSION: %s\n" "${devkit_distro_version}"
    printf "  SDK Platform Version : %s\n" "${sdk_expected_version}"
    printf "  SDK release file     : %s\n" "${sdk_release}"
    sed 's/^/    /' "${sdk_release}"
    printf "\nPlease update your DevKit to %s, then reconnect.%b\n" "${sdk_expected_version}" "${c_reset}"
  } >&2
  return 1
}

sync_neat_framework_to_devkit() {
  local user="$1"
  local ip="$2"
  local port="$3"
  local sync_enabled="${DEVKIT_NEAT_SYNC:-ON}"
  local sync_required="${DEVKIT_NEAT_SYNC_REQUIRED:-OFF}"
  local sysroot="${SYSROOT:-/opt/toolchain/aarch64/modalix}"
  local cache_dir="${DEVKIT_NEAT_SYNC_CACHE_DIR:-${sysroot}/neat-install-packages}"
  local c_yellow="" c_green="" c_reset=""

  if [[ -t 2 ]]; then
    c_yellow=$'\033[1;33m'
    c_reset=$'\033[0m'
  fi
  if [[ -t 1 ]]; then
    c_green=$'\033[1;32m'
    c_reset=$'\033[0m'
  fi

  neat_sync_warn() {
    printf "%b%s%b\n" "${c_yellow}" "$*" "${c_reset}" >&2
  }

  neat_sync_fail_or_continue() {
    local msg="$1"
    neat_sync_warn "${msg}"
    if [[ "${sync_required}" == "ON" ]]; then
      return 1
    fi
    return 0
  }

  if ! sdk_bundles_neat_core; then
    echo "Neat Core is not bundled in this platform SDK; skipping DevKit Core synchronization."
    return 0
  fi

  case "${sync_enabled}" in
    OFF|off|0|false|FALSE|no|NO)
      echo "Neat framework DevKit sync disabled by DEVKIT_NEAT_SYNC=${sync_enabled}."
      return 0
      ;;
  esac

  echo "Checking Neat framework versions between SDK and DevKit..."

  if [[ ! -d "${cache_dir}" ]]; then
    neat_sync_fail_or_continue "WARNING: Neat framework SDK cache not found: ${cache_dir}"
    return $?
  fi
  if [[ ! -f "${cache_dir}/install_neat_framework.sh" ]]; then
    neat_sync_fail_or_continue "WARNING: Neat framework installer missing from SDK cache: ${cache_dir}/install_neat_framework.sh"
    return $?
  fi
  if [[ ! -f "${cache_dir}/manifest.json" ]]; then
    neat_sync_fail_or_continue "WARNING: Neat framework package manifest missing from SDK cache: ${cache_dir}/manifest.json"
    return $?
  fi
  if ! command -v dpkg-deb >/dev/null 2>&1; then
    neat_sync_fail_or_continue "WARNING: dpkg-deb is required to inspect SDK Neat framework package versions."
    return $?
  fi
  if ! command -v scp >/dev/null 2>&1; then
    neat_sync_fail_or_continue "WARNING: scp is required to copy Neat framework install artifacts to the DevKit."
    return $?
  fi

  local -a deb_files=()
  local -a wheel_files=()
  mapfile -t deb_files < <(find "${cache_dir}" -maxdepth 1 -type f -name '*.deb' | sort)
  mapfile -t wheel_files < <(find "${cache_dir}" -maxdepth 1 -type f -name '*.whl' | sort)

  if [[ "${#deb_files[@]}" -lt 1 ]]; then
    neat_sync_fail_or_continue "WARNING: No Neat framework deb packages found in SDK cache: ${cache_dir}"
    return $?
  fi
  if [[ "${#wheel_files[@]}" -lt 1 ]]; then
    neat_sync_fail_or_continue "WARNING: No Neat framework Python wheel found in SDK cache: ${cache_dir}"
    return $?
  fi
  if [[ "${#wheel_files[@]}" -gt 1 ]]; then
    neat_sync_warn "WARNING: Multiple wheels found in SDK cache; using $(basename "${wheel_files[0]}")."
  fi

  local -a expected_entries=()
  local -a expected_deb_names=()
  local deb pkg version wheel_file wheel_base wheel_name wheel_version
  for deb in "${deb_files[@]}"; do
    pkg="$(dpkg-deb -f "${deb}" Package 2>/dev/null || true)"
    version="$(dpkg-deb -f "${deb}" Version 2>/dev/null || true)"
    if [[ -z "${pkg}" || -z "${version}" ]]; then
      neat_sync_fail_or_continue "WARNING: Could not read package metadata from $(basename "${deb}")."
      return $?
    fi
    expected_entries+=("deb|${pkg}|${version}|$(basename "${deb}")")
    expected_deb_names+=("${pkg}")
  done

  wheel_file="${wheel_files[0]}"
  wheel_base="$(basename "${wheel_file}")"
  wheel_base="${wheel_base%.whl}"
  wheel_name="${wheel_base%%-*}"
  wheel_version="${wheel_base#*-}"
  wheel_version="${wheel_version%%-*}"
  if [[ -z "${wheel_name}" || -z "${wheel_version}" || "${wheel_name}" == "${wheel_base}" ]]; then
    neat_sync_fail_or_continue "WARNING: Could not parse Python wheel name/version from $(basename "${wheel_file}")."
    return $?
  fi
  expected_entries+=("wheel|${wheel_name}|${wheel_version}|$(basename "${wheel_file}")")

  query_devkit_neat_versions() {
    ssh -T -p "${port}" -o BatchMode=yes -o ConnectTimeout=8 "${user}@${ip}" bash -s -- "${wheel_name}" "${expected_deb_names[@]}" <<'EOS'
set -euo pipefail
wheel_name="$1"
shift || true

for pkg in "$@"; do
  if version="$(dpkg-query -W -f='${Version}' "${pkg}" 2>/dev/null)"; then
    printf 'deb|%s|%s\n' "${pkg}" "${version}"
  else
    printf 'deb|%s|missing\n' "${pkg}"
  fi
done

wheel_version="missing"
py="${HOME}/pyneat/bin/python"
if [[ -x "${py}" ]]; then
  if version="$("${py}" - "${wheel_name}" 2>/dev/null <<'PY'
import importlib.metadata
import sys

try:
    print(importlib.metadata.version(sys.argv[1]))
except importlib.metadata.PackageNotFoundError:
    raise SystemExit(1)
PY
)"; then
    if [[ -n "${version}" ]]; then
      wheel_version="${version}"
    fi
  fi

  if [[ "${wheel_version}" == "missing" ]]; then
    if version="$("${py}" -m pip show "${wheel_name}" 2>/dev/null | awk -F': ' '/^Version:/ { print $2; exit }' || true)"; then
      if [[ -n "${version}" ]]; then
        wheel_version="${version}"
      fi
    fi
  fi
fi

printf 'wheel|%s|%s\n' "${wheel_name}" "${wheel_version}"
EOS
  }

  local -a actual_entries=()
  local actual_output=""
  if ! actual_output="$(query_devkit_neat_versions)"; then
    neat_sync_warn "WARNING: Could not query NEAT framework versions from DevKit; treating DevKit as out of sync."
    actual_entries=()
  elif [[ -n "${actual_output}" ]]; then
    mapfile -t actual_entries <<< "${actual_output}"
  fi

  compare_neat_versions() {
    local -n _actual_entries_ref="$1"
    local -n _mismatch_lines_ref="$2"
    local -n _match_lines_ref="$3"
    local -A actual_versions=()
    local entry type name expected file actual

    for entry in "${_actual_entries_ref[@]}"; do
      IFS='|' read -r type name actual <<< "${entry}"
      [[ -n "${type}" && -n "${name}" ]] || continue
      actual_versions["${type}|${name}"]="${actual:-missing}"
    done

    for entry in "${expected_entries[@]}"; do
      IFS='|' read -r type name expected file <<< "${entry}"
      actual="${actual_versions["${type}|${name}"]:-missing}"
      if [[ "${actual}" == "${expected}" ]]; then
        _match_lines_ref+=("  ${type} ${name}: ${expected}")
      else
        _mismatch_lines_ref+=("  ${type} ${name}: SDK=${expected}, DevKit=${actual}")
      fi
    done
  }

  local -a mismatch_lines=()
  local -a match_lines=()
  compare_neat_versions actual_entries mismatch_lines match_lines

  print_neat_sync_success() {
    {
      printf "%bNEAT framework versions are in sync between SDK and DevKit.\n" "${c_green}"
      printf '%s\n' "${match_lines[@]}"
      printf "%b" "${c_reset}"
    }
  }

  if [[ "${#mismatch_lines[@]}" -eq 0 ]]; then
    print_neat_sync_success
    return 0
  fi

  {
    printf "%bNeat framework is out of sync between SDK and DevKit.\n" "${c_yellow}"
    printf '%s\n' "${mismatch_lines[@]}"
    if [[ "${#match_lines[@]}" -gt 0 ]]; then
      printf "\nAlready in sync:\n"
      printf '%s\n' "${match_lines[@]}"
    fi
    printf "\nInstalling SDK Neat framework packages on the DevKit...%b\n" "${c_reset}"
  } >&2

  local remote_dir="/tmp/sima-neat-install-$(date +%Y%m%d-%H%M%S)"
  local -a deploy_files=("${deb_files[@]}" "${wheel_file}" "${cache_dir}/install_neat_framework.sh" "${cache_dir}/manifest.json")
  # Pairing must forward the same admission and install metadata as Core's
  # own SDK-to-DevKit installer, not just the package payloads.
  if [[ " ${expected_deb_names[*]} " == *" simaai-scheduler "* ]] &&
      [[ ! -f "${cache_dir}/scheduler_platform_admission.py" || -L "${cache_dir}/scheduler_platform_admission.py" ]]; then
    neat_sync_fail_or_continue "WARNING: Scheduler Platform admission delegate missing from SDK cache: ${cache_dir}/scheduler_platform_admission.py"
    return $?
  fi
  local resource
  for resource in install_sentinel.sh scheduler_platform_admission.py neat-install-manifest.txt resolved-deps-manifest.json; do
    if [[ -f "${cache_dir}/${resource}" ]]; then
      deploy_files+=("${cache_dir}/${resource}")
    fi
  done

  if ! ssh -T -p "${port}" -o BatchMode=yes -o ConnectTimeout=8 "${user}@${ip}" "mkdir -p '${remote_dir}'"; then
    neat_sync_fail_or_continue "WARNING: Failed to create Neat framework install directory on DevKit: ${remote_dir}"
    return $?
  fi

  if ! scp -P "${port}" -o BatchMode=yes -o ConnectTimeout=8 "${deploy_files[@]}" "${user}@${ip}:${remote_dir}/"; then
    ssh -T -p "${port}" -o BatchMode=yes -o ConnectTimeout=8 "${user}@${ip}" "rm -rf '${remote_dir}'" >/dev/null 2>&1 || true
    neat_sync_fail_or_continue "WARNING: Failed to copy Neat framework install artifacts to DevKit."
    return $?
  fi

  local remote_install_cmd
  remote_install_cmd="set -euo pipefail
remote_dir=$(printf '%q' "${remote_dir}")
cleanup_remote_artifacts() {
  rm -rf \"\${remote_dir}\"
}
trap cleanup_remote_artifacts EXIT
chmod +x \"\${remote_dir}/install_neat_framework.sh\"
cd \"\${remote_dir}\"
NEAT_INSTALLER_SKIP_DEVKIT_SYNC=ON bash ./install_neat_framework.sh --local"

  local -a ssh_install_args=(ssh -p "${port}" -o BatchMode=yes -o ConnectTimeout=8)
  if [[ -t 0 && -t 1 ]]; then
    ssh_install_args+=(-t)
  else
    ssh_install_args+=(-T)
  fi
  ssh_install_args+=("${user}@${ip}" "bash -lc $(printf '%q' "${remote_install_cmd}")")

  if ! "${ssh_install_args[@]}"; then
    ssh -T -p "${port}" -o BatchMode=yes -o ConnectTimeout=8 "${user}@${ip}" "rm -rf '${remote_dir}'" >/dev/null 2>&1 || true
    neat_sync_fail_or_continue "WARNING: Failed to install SDK NEAT framework packages on DevKit."
    return $?
  fi

  actual_entries=()
  actual_output=""
  if ! actual_output="$(query_devkit_neat_versions)"; then
    neat_sync_fail_or_continue "WARNING: Could not verify NEAT framework versions after DevKit install."
    return $?
  elif [[ -n "${actual_output}" ]]; then
    mapfile -t actual_entries <<< "${actual_output}"
  fi

  mismatch_lines=()
  match_lines=()
  compare_neat_versions actual_entries mismatch_lines match_lines
  if [[ "${#mismatch_lines[@]}" -eq 0 ]]; then
    print_neat_sync_success
    return 0
  fi

  {
    printf "%bWARNING: NEAT framework versions are still out of sync after DevKit install.\n" "${c_yellow}"
    printf '%s\n' "${mismatch_lines[@]}"
    printf "%b" "${c_reset}"
  } >&2
  if [[ "${sync_required}" == "ON" ]]; then
    return 1
  fi
  return 0
}

copy_insight_port_map_to_devkit() {
  local user="$1"
  local ip="$2"
  local port="$3"
  local local_port_map="${HOME}/.insight-config/neat-port-map.json"
  local remote_config_dir=".insight-config"
  local remote_port_map="${remote_config_dir}/neat-port-map.json"
  local c_yellow="" c_green="" c_reset=""

  if [[ ! -f "${local_port_map}" ]]; then
    return 0
  fi

  if [[ -t 2 ]]; then
    c_yellow=$'\033[1;33m'
    c_reset=$'\033[0m'
  fi
  if [[ -t 1 ]]; then
    c_green=$'\033[1;32m'
    c_reset=$'\033[0m'
  fi

  if ! command -v scp >/dev/null 2>&1; then
    printf "%bWARNING:%b scp is required to copy Insight port map to DevKit.\n" "${c_yellow}" "${c_reset}" >&2
    return 0
  fi

  echo "Copying Insight port map to DevKit ${user}@${ip}:${remote_port_map}"
  if ! ssh -T -p "${port}" -o BatchMode=yes -o ConnectTimeout=8 "${user}@${ip}" "mkdir -p '${remote_config_dir}'"; then
    printf "%bWARNING:%b Failed to create DevKit Insight config directory: ~/%s\n" "${c_yellow}" "${c_reset}" "${remote_config_dir}" >&2
    return 0
  fi

  if ! scp -P "${port}" -o BatchMode=yes -o ConnectTimeout=8 "${local_port_map}" "${user}@${ip}:${remote_port_map}"; then
    printf "%bWARNING:%b Failed to copy Insight port map to DevKit: ~/%s\n" "${c_yellow}" "${c_reset}" "${remote_port_map}" >&2
    return 0
  fi

  printf "%bInsight port map copied to DevKit: ~/%s%b\n" "${c_green}" "${remote_port_map}" "${c_reset}"
  return 0
}

if [[ "${DEVKIT_SH_FUNCTIONS_ONLY:-0}" == "1" ]]; then
  return 0
fi

_DEVKIT_IP="${1:-${DEVKIT_SYNC_DEVKIT_IP:-}}"
_DEVKIT_USER="${2:-sima}"
_DEVKIT_PORT="${3:-22}"
_HOST_IP="${NFS_SERVER_HOST_IP:-}"
_HOST_EXPORT_PATH="${DEVKIT_HOST_EXPORT_PATH:-}"
_HOST_PLATFORM="${DEVKIT_HOST_PLATFORM:-linux}"
_DEFAULT_MOUNT_PATH="${DEVKIT_SYNC_MOUNT_PATH:-/workspace}"
_LOCAL_WORKSPACE_ROOT="${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}"
_RSYNC_REMOTE_ROOT="${DEVKIT_RSYNC_REMOTE_ROOT:-/workspace-rsync}"
_RSYNC_HELPER="${DEVKIT_RSYNC_HELPER:-/usr/local/bin/devkit-sync-rsync.sh}"

devkit_sync_noninteractive() {
  case "${DEVKIT_SYNC_NONINTERACTIVE:-}" in
    1|true|TRUE|yes|YES|on|ON) return 0 ;;
    *) return 1 ;;
  esac
}

devkit_sync_default_password() {
  local user="$1"

  if [[ -n "${DEVKIT_SYNC_PASSWORD:-}" ]]; then
    printf '%s' "${DEVKIT_SYNC_PASSWORD}"
    return 0
  fi

  if [[ -n "${DEVKIT_SYNC_SUDO_PASSWORD:-}" ]]; then
    printf '%s' "${DEVKIT_SYNC_SUDO_PASSWORD}"
    return 0
  fi

  if [[ "${user}" == "sima" ]]; then
    printf '%s' "edgeai"
    return 0
  fi

  return 1
}

if [[ -z "${_HOST_IP}" || -z "${_HOST_EXPORT_PATH}" ]]; then
  echo "Missing host export info in environment." >&2
  echo "Expected NFS_SERVER_HOST_IP and DEVKIT_HOST_EXPORT_PATH from SDK setup." >&2
  return 1
fi

if [[ ! "${_DEVKIT_PORT}" =~ ^[0-9]+$ ]] || (( _DEVKIT_PORT < 1 || _DEVKIT_PORT > 65535 )); then
  echo "Invalid port: ${_DEVKIT_PORT}" >&2
  return 2
fi

_c_info="" _c_error="" _c_warn="" _c_reset=""
if [[ -t 1 ]]; then
  _c_info=$'\033[1;34m'
  _c_error=$'\033[1;31m'
  _c_warn=$'\033[1;33m'
  _c_reset=$'\033[0m'
fi
cat <<EOF
${_c_info}
============================================================
  Setting Up DevKit Connection
  eLxr SDK container  ->  DevKit
============================================================
${_c_reset}
EOF

printf "\nDevKit NFS client setup\n"
printf "DevKit: %s@%s:%s\n" "${_DEVKIT_USER}" "${_DEVKIT_IP}" "${_DEVKIT_PORT}"
printf "Host export: %s:%s\n" "${_HOST_IP}" "${_HOST_EXPORT_PATH}"
printf "Reminder: NFS workspace is shared bi-directionally.\n\n"

if [[ "${_HOST_PLATFORM}" == "darwin" ]]; then
  _NFS_OPTS="vers=3,proto=tcp,mountproto=tcp,nolock,soft,timeo=50,retrans=1,_netdev,nofail,x-systemd.automount"
else
  _NFS_OPTS="vers=4,proto=tcp,soft,timeo=50,retrans=1,_netdev,nofail,x-systemd.automount"
fi
_DEFAULT_DEVKIT_PASSWORD=""
if devkit_sync_default_password "${_DEVKIT_USER}" >/dev/null; then
  _DEFAULT_DEVKIT_PASSWORD="$(devkit_sync_default_password "${_DEVKIT_USER}")"
fi

mkdir -p "${HOME}/.ssh"
chmod 700 "${HOME}/.ssh"
if [[ ! -f "${HOME}/.ssh/id_ed25519" ]]; then
  ssh-keygen -t ed25519 -N "" -f "${HOME}/.ssh/id_ed25519" -C "devkit-sync@$(hostname)" >/dev/null
fi
ssh-keyscan -H -p "${_DEVKIT_PORT}" "${_DEVKIT_IP}" >> "${HOME}/.ssh/known_hosts" 2>/dev/null || true
chmod 600 "${HOME}/.ssh/known_hosts"

echo "Installing/refreshing SSH key for ${_DEVKIT_USER}@${_DEVKIT_IP}"
_SSH_COPY_ID_OPTS=(-o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new)
if devkit_sync_noninteractive; then
  if [[ -n "${_DEFAULT_DEVKIT_PASSWORD}" ]]; then
    if ! command -v sshpass >/dev/null 2>&1; then
      echo "Non-interactive SSH key install requires sshpass when password auth is needed." >&2
      return 1
    fi
    _SSHPASS_ENV=(SSHPASS="${_DEFAULT_DEVKIT_PASSWORD}")
    _SSH_COPY_ID_CMD=(env "${_SSHPASS_ENV[@]}" sshpass -e ssh-copy-id)
  else
    _SSH_COPY_ID_OPTS+=(-o BatchMode=yes)
    _SSH_COPY_ID_CMD=(ssh-copy-id)
  fi
else
  _SSH_COPY_ID_CMD=(ssh-copy-id)
fi
if ! timeout --foreground 120 "${_SSH_COPY_ID_CMD[@]}" -i "${HOME}/.ssh/id_ed25519.pub" -p "${_DEVKIT_PORT}" "${_SSH_COPY_ID_OPTS[@]}" "${_DEVKIT_USER}@${_DEVKIT_IP}"; then
  echo "Failed to install SSH key for ${_DEVKIT_USER}@${_DEVKIT_IP}:${_DEVKIT_PORT}." >&2
  echo "Hint: verify the DevKit IP/port, that SSH is running, and that the user is reachable before retrying." >&2
  return 1
fi

check_devkit_sdk_version_compatibility "${_DEVKIT_USER}" "${_DEVKIT_IP}" "${_DEVKIT_PORT}"
_DEVKIT_COMPAT_STATUS=$?
if (( _DEVKIT_COMPAT_STATUS != 0 )); then
  return "${_DEVKIT_COMPAT_STATUS}"
fi

_KERRIGAN_NFS=0
_KERRIGAN_PROBE_STATUS=0
check_remote_kerrigan_nfs "${_DEVKIT_USER}" "${_DEVKIT_IP}" "${_DEVKIT_PORT}" || _KERRIGAN_PROBE_STATUS=$?
case "${_KERRIGAN_PROBE_STATUS}" in
  0)
    _KERRIGAN_NFS=1
    _MOUNT_POINT=/workspace
    echo "Kerrigan-managed DevKit: using the approved NFS helper at /workspace."
    echo "Keeping device permissions unchanged; Neat/PyNeat are managed by Kerrigan."
    ;;
  1) ;; # Unmanaged DevKit: retain the existing setup flow.
  *) return 1 ;;
esac

if [[ "${_KERRIGAN_NFS}" == "0" ]]; then
  if devkit_sync_noninteractive; then
    _MOUNT_POINT="${_DEFAULT_MOUNT_PATH}"
    echo "Non-interactive mode: using default DevKit mount path ${_MOUNT_POINT}"
  else
    read -r -p "Destination mount path on DevKit [${_DEFAULT_MOUNT_PATH}]: " _MOUNT_POINT
    _MOUNT_POINT="${_MOUNT_POINT:-${_DEFAULT_MOUNT_PATH}}"
  fi
  if [[ "${_MOUNT_POINT}" != /* ]]; then
    echo "Please provide an absolute path (must start with '/')." >&2
    return 2
  fi
fi

if [[ "${_KERRIGAN_NFS}" == "0" && "${_DEVKIT_USER}" != "root" ]]; then
  _DEVKIT_SUDO_STATUS=0
  check_remote_passwordless_sudo "${_DEVKIT_USER}" "${_DEVKIT_IP}" "${_DEVKIT_PORT}" || _DEVKIT_SUDO_STATUS=$?
  if (( _DEVKIT_SUDO_STATUS == 2 )); then
    echo "Could not determine whether '${_DEVKIT_USER}' has passwordless sudo on ${_DEVKIT_IP}; leaving sudoers unchanged." >&2
    echo "Hint: rerun setup. If this keeps happening, check the DevKit for a stuck 'sudo -n true' process." >&2
    return 1
  fi
  if (( _DEVKIT_SUDO_STATUS != 0 )); then
    echo ""
    echo "DevKit user '${_DEVKIT_USER}' does not have passwordless sudo."
    echo "This script can apply a one-time sudoers change:"
    echo "  ${_DEVKIT_USER} ALL=(ALL) NOPASSWD:ALL"
    if devkit_sync_noninteractive; then
      if [[ -n "${_DEFAULT_DEVKIT_PASSWORD}" ]]; then
        _ALLOW_NOPASSWD="y"
        echo "Non-interactive mode: applying passwordless sudo setup using the default sudo password for '${_DEVKIT_USER}'."
      else
        _ALLOW_NOPASSWD="n"
        echo "Non-interactive mode: accepting default 'no' for passwordless sudo setup."
      fi
    else
      read -r -p "Apply this change on ${_DEVKIT_IP}? [Y/n]: " _ALLOW_NOPASSWD
    fi
    case "${_ALLOW_NOPASSWD,,}" in
      ""|y|yes)
        echo "Applying passwordless sudo setup for ${_DEVKIT_USER}@${_DEVKIT_IP}."
        _REMOTE_SUDO_PASSWORD="${_DEFAULT_DEVKIT_PASSWORD}"
        if ! devkit_sync_noninteractive; then
          if [[ -n "${_DEFAULT_DEVKIT_PASSWORD}" ]]; then
            read -r -s -p "Enter sudo password for ${_DEVKIT_USER}@${_DEVKIT_IP} [press Enter for default]: " _REMOTE_SUDO_PASSWORD_INPUT
            echo ""
            _REMOTE_SUDO_PASSWORD="${_REMOTE_SUDO_PASSWORD_INPUT:-${_DEFAULT_DEVKIT_PASSWORD}}"
          else
            read -r -s -p "Enter sudo password for ${_DEVKIT_USER}@${_DEVKIT_IP}: " _REMOTE_SUDO_PASSWORD
            echo ""
          fi
        fi
        if [[ -z "${_REMOTE_SUDO_PASSWORD}" ]]; then
          echo "Remote sudo password is required." >&2
          return 1
        fi
        if ! timeout --foreground 120 ssh -T -p "${_DEVKIT_PORT}" -o ConnectTimeout=8 "${_DEVKIT_USER}@${_DEVKIT_IP}" bash -s -- "${_DEVKIT_USER}" "${_REMOTE_SUDO_PASSWORD}" <<'EOS'
set -euo pipefail
u="$1"
pw="$2"
sudoers_line="${u} ALL=(ALL) NOPASSWD:ALL"
tmp_sudoers="$(mktemp)"
run_sudo() {
  printf '%s\n' "${pw}" | sudo -S -p '' "$@"
}
echo "[devkit] validating sudo access for ${u}..."
run_sudo -v
run_sudo mkdir -p /etc/sudoers.d
printf '%s\n' "${sudoers_line}" > "${tmp_sudoers}"
run_sudo install -m 0440 "${tmp_sudoers}" "/etc/sudoers.d/90-${u}-nopasswd"
run_sudo visudo -cf "/etc/sudoers.d/90-${u}-nopasswd"
run_sudo grep -qxF "${sudoers_line}" "/etc/sudoers.d/90-${u}-nopasswd"
sudo -n true
rm -f "${tmp_sudoers}"
EOS
        then
          echo "Failed to configure passwordless sudo for ${_DEVKIT_USER}@${_DEVKIT_IP}." >&2
          echo "Hint: confirm the remote sudo password is correct and retry, or rerun as root user." >&2
          return 1
        fi
        echo "Passwordless sudo configured successfully for ${_DEVKIT_USER}@${_DEVKIT_IP}."
        ;;
      *)
        echo "Passwordless sudo setup skipped by user." >&2
        echo "Hint: rerun as root user: source devkit.sh ${_DEVKIT_IP} root ${_DEVKIT_PORT}" >&2
        return 1
        ;;
    esac
  fi
fi

if [[ "${_KERRIGAN_NFS}" == "0" ]] && ! sync_neat_framework_to_devkit "${_DEVKIT_USER}" "${_DEVKIT_IP}" "${_DEVKIT_PORT}"; then
  return 1
fi

echo "Configuring remote NFS mount..."
_NFS_CONFIGURED=0
if [[ "${_KERRIGAN_NFS}" == "1" ]]; then
  _KERRIGAN_NFS_VERSION=4
  [[ "${_HOST_PLATFORM}" != "darwin" ]] || _KERRIGAN_NFS_VERSION=3
  if ! mount_kerrigan_sdk_workspace "${_DEVKIT_USER}" "${_DEVKIT_IP}" "${_DEVKIT_PORT}" "${_HOST_IP}" "${_HOST_EXPORT_PATH}" "${_KERRIGAN_NFS_VERSION}"; then
    echo "Kerrigan NFS setup failed. Expected ${_HOST_IP}:${_HOST_EXPORT_PATH} at /workspace. Check the control-plane SDK mount or active CloudEx connection and approved export with the administrator; no sudoers changes were attempted." >&2
    return 1
  fi
  _NFS_CONFIGURED=1
elif ! ssh -T -p "${_DEVKIT_PORT}" -o BatchMode=yes -o ConnectTimeout=8 "${_DEVKIT_USER}@${_DEVKIT_IP}" bash -s -- "${_HOST_IP}" "${_HOST_EXPORT_PATH}" "${_MOUNT_POINT}" "${_NFS_OPTS}" "${_DEVKIT_USER}" <<'EOS'
set -euo pipefail
host_ip="$1"
host_export="$2"
mount_point="$3"
mount_opts="$4"
remote_user="$5"

if [[ "$(id -u)" -eq 0 ]]; then
  SUDO=""
elif sudo -n true >/dev/null 2>&1; then
  SUDO="sudo"
else
  echo "ERROR: remote user requires sudo password but non-interactive SSH was requested." >&2
  echo "Use passwordless sudo for this user, or rerun with root user." >&2
  exit 10
fi

as_root() {
  if [[ -n "${SUDO}" ]]; then
    sudo "$@"
  else
    "$@"
  fi
}

if ! dpkg -s nfs-common >/dev/null 2>&1; then
  as_root apt-get update --allow-releaseinfo-change
  as_root apt-get install -y --no-install-recommends nfs-common
fi

as_root mkdir -p "$mount_point"

# Always clear stale mounts from this host first (avoids blocked hard mounts).
if command -v findmnt >/dev/null 2>&1; then
  while read -r tgt; do
    [[ -n "${tgt}" ]] || continue
    echo "[devkit] unmounting stale NFS mount ${tgt} from ${host_ip}:*"
    as_root umount -lf "$tgt" || true
  done < <(findmnt -rn -t nfs,nfs4 -o TARGET,SOURCE | awk -v h="${host_ip}:" '$2 ~ ("^" h) {print $1}')
fi

# Ensure requested target mountpoint is detached as well.
if mountpoint -q "$mount_point"; then
  as_root umount -lf "$mount_point" || true
fi

src="${host_ip}:${host_export}"
as_root mount -t nfs -o "$mount_opts" "$src" "$mount_point"

# Persist fstab entry.
tmpf="$(mktemp)"
# Drop any stale entries for this source or mountpoint (any fs type/options).
awk -v s="${src}" -v m="${mount_point}" '
  /^[[:space:]]*#/ || NF==0 { print; next }
  ($1 == s) || ($2 == m) { next }
  { print }
' /etc/fstab > "$tmpf"
echo "${src} ${mount_point} nfs ${mount_opts} 0 0" >> "$tmpf"
as_root cp "$tmpf" /etc/fstab
rm -f "$tmpf"

# Ensure systemd sees the new fstab before future reconnect/reboot cycles.
as_root systemctl daemon-reload >/dev/null 2>&1 || true

# Install a lightweight watchdog to recover stale mounts automatically.
watchdog_script="/usr/local/sbin/devkit-nfs-watchdog.sh"
as_root install -d -m 0755 /usr/local/sbin
as_root tee "$watchdog_script" >/dev/null <<EOF
#!/usr/bin/env bash
set -euo pipefail
mp="${mount_point}"
src="${src}"
opts="${mount_opts}"
if findmnt -rn -T "\${mp}" -o SOURCE,FSTYPE | awk -v src="\${src}" '
  \$1 == src && \$2 ~ /^nfs/ { found=1 }
  END { exit found ? 0 : 1 }
'; then
  timeout 5 stat "\${mp}/." >/dev/null 2>&1 && exit 0
fi

umount -lf "\${mp}" >/dev/null 2>&1 || true
mount -t nfs -o "\${opts}" "\${src}" "\${mp}"
EOF
as_root chmod 0755 "$watchdog_script"

as_root tee /etc/systemd/system/devkit-nfs-watchdog.service >/dev/null <<'EOF'
[Unit]
Description=DevKit NFS watchdog remount
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/devkit-nfs-watchdog.sh
EOF

as_root tee /etc/systemd/system/devkit-nfs-watchdog.timer >/dev/null <<'EOF'
[Unit]
Description=Run DevKit NFS watchdog every minute

[Timer]
OnBootSec=30s
OnUnitActiveSec=60s
Unit=devkit-nfs-watchdog.service
AccuracySec=5s

[Install]
WantedBy=timers.target
EOF

as_root systemctl daemon-reload >/dev/null 2>&1 || true
as_root systemctl enable --now devkit-nfs-watchdog.timer >/dev/null 2>&1 || true

# Validate effective runtime mount options.
if command -v findmnt >/dev/null 2>&1; then
  eff_opts="$(findmnt -rn -o OPTIONS --target "$mount_point" || true)"
  echo "[devkit] effective mount opts: ${eff_opts}"
  if [[ "${eff_opts}" != *"soft"* ]]; then
    echo "[devkit] WARNING: effective mount does not include 'soft' (old mount options may still be active)" >&2
  fi
fi
echo "[devkit] watchdog: devkit-nfs-watchdog.timer enabled (60s interval)"

# Git safety: mark NFS workspace safe for the target user to avoid dubious ownership errors.
if command -v git >/dev/null 2>&1; then
  if [[ -n "${SUDO}" ]]; then
    sudo -u "${remote_user}" git config --global --add safe.directory "${mount_point}" || true
    sudo -u "${remote_user}" git config --global --add safe.directory "${mount_point}/*" || true
  else
    git config --global --add safe.directory "${mount_point}" || true
    git config --global --add safe.directory "${mount_point}/*" || true
  fi
  echo "[devkit] git safe.directory configured for ${remote_user}: ${mount_point} and ${mount_point}/*"
fi
EOS
then
  printf "%bERROR: DevKit NFS workspace setup was not successful.%b\n" "${_c_error}" "${_c_reset}" >&2
  echo "Failed to configure NFS mount on ${_DEVKIT_USER}@${_DEVKIT_IP}." >&2
  echo "SSH is configured, so the SDK will continue and keep dk shell available." >&2
  echo "Hint: ensure ${_DEVKIT_USER} has passwordless sudo, or rerun as root: source devkit.sh ${_DEVKIT_IP} root ${_DEVKIT_PORT}" >&2
else
  _NFS_CONFIGURED=1
fi

_SYNC_METHOD="none"
_ACTIVE_REMOTE_ROOT="${_MOUNT_POINT}"
_SYNC_HINT=""
if [[ "${_NFS_CONFIGURED}" == "1" ]]; then
  _SYNC_METHOD="nfs"
  _ACTIVE_REMOTE_ROOT="${_MOUNT_POINT}"
else
  case "${DEVKIT_RSYNC_FALLBACK:-ON}" in
    OFF|off|0|false|FALSE|no|NO)
      _SYNC_METHOD="none"
      _ACTIVE_REMOTE_ROOT="${_RSYNC_REMOTE_ROOT}"
      _SYNC_HINT="NFS failed and rsync fallback is disabled by DEVKIT_RSYNC_FALLBACK=${DEVKIT_RSYNC_FALLBACK}."
      printf "%bWARNING:%b rsync fallback disabled; only dk shell will be available.\n" "${_c_warn}" "${_c_reset}" >&2
      ;;
    *)
      if [[ -x "${_RSYNC_HELPER}" ]] && "${_RSYNC_HELPER}" setup --devkit "${_DEVKIT_IP}" --user "${_DEVKIT_USER}" --port "${_DEVKIT_PORT}" --local "${_LOCAL_WORKSPACE_ROOT}" --remote "${_RSYNC_REMOTE_ROOT}"; then
        _SYNC_METHOD="rsync"
        _ACTIVE_REMOTE_ROOT="${_RSYNC_REMOTE_ROOT}"
        _SYNC_HINT="NFS failed; using rsync-over-SSH fallback."
        printf "%bWARNING:%b using rsync fallback: %s -> %s@%s:%s\n" "${_c_warn}" "${_c_reset}" "${_LOCAL_WORKSPACE_ROOT}" "${_DEVKIT_USER}" "${_DEVKIT_IP}" "${_RSYNC_REMOTE_ROOT}" >&2
      else
        _SYNC_METHOD="none"
        _ACTIVE_REMOTE_ROOT="${_RSYNC_REMOTE_ROOT}"
        _SYNC_HINT="NFS failed and rsync fallback setup was not available."
        printf "%bWARNING:%b rsync fallback setup failed; only dk shell will be available.\n" "${_c_warn}" "${_c_reset}" >&2
      fi
      ;;
  esac
fi

export DEVKIT_SYNC_METHOD="${_SYNC_METHOD}"
export DEVKIT_SYNC_LOCAL_ROOT="${_LOCAL_WORKSPACE_ROOT}"
export DEVKIT_SYNC_REMOTE_ROOT="${_ACTIVE_REMOTE_ROOT}"
export DEVKIT_SYNC_NFS_MOUNT_POINT="${_MOUNT_POINT}"
export DEVKIT_RSYNC_REMOTE_ROOT="${_RSYNC_REMOTE_ROOT}"
export DEVKIT_RSYNC_HELPER="${_RSYNC_HELPER}"
export DEVKIT_SYNC_HINT="${_SYNC_HINT}"
export DEVKIT_SYNC_TARGET="${_DEVKIT_IP}:${_ACTIVE_REMOTE_ROOT}"
export DEVKIT_SYNC_DEVKIT_IP="${_DEVKIT_IP}"
# Host IP neat-insight advertises in its URL / WebRTC iceHost. Refresh from the
# current NFS host IP (_HOST_IP) so it tracks this (re-)point, and persist it
# below so the neat-insight supervisor wrapper can export it into the service.
export CONTAINER_HOST_IP="${_HOST_IP}"
if [[ -z "${DEVKIT_SYNC_ORIG_PS1:-}" ]]; then
  export DEVKIT_SYNC_ORIG_PS1="${PS1:-\u@\h:\w\$ }"
fi
_PS1_PREFIX="\[\e[1;32m\][DevKit ${DEVKIT_SYNC_TARGET}]\[\e[0m\] "
export DEVKIT_PROMPT_DIRTRIM="${DEVKIT_PROMPT_DIRTRIM:-3}"
export PROMPT_DIRTRIM="${DEVKIT_PROMPT_DIRTRIM}"
export PS1="${_PS1_PREFIX}${DEVKIT_SYNC_ORIG_PS1}"
export DEVKIT_SYNC_MOUNT_POINT="${_MOUNT_POINT}"
export DEVKIT_SYNC_DEVKIT_USER="${_DEVKIT_USER}"
export DEVKIT_SYNC_DEVKIT_PORT="${_DEVKIT_PORT}"
export SDK_IMAGE_BRANCH="${SDK_IMAGE_BRANCH:-${SDK_GIT_BRANCH:-main}}"
export SDK_PROMPT_REF="${SDK_RELEASE_REF:-${SDK_IMAGE_TAG:-latest}}"
export SDK_IMAGE_TAG="${SDK_IMAGE_TAG:-${SDK_PROMPT_REF}}"
__devkit_prompt_slug() {
  local value="${1-}"
  value="${value//\//-}"
  value="${value//_/-}"
  value="$(printf '%s' "${value}" | tr '[:upper:]' '[:lower:]')"
  value="$(printf '%s' "${value}" | sed -E 's/[^a-z0-9-]+/-/g; s/-+/-/g; s/^-|-$//g')"
  printf '%s' "${value:-unknown}"
}
export SDK_PROMPT_HOSTNAME="${SDK_PROMPT_HOSTNAME:-neat-sdk-$(__devkit_prompt_slug "${SDK_PROMPT_REF}")}"

__devkit_rewrite_prompt_hostname() {
  local prompt="${1-}"
  prompt="${prompt//\\h/${SDK_PROMPT_HOSTNAME}}"
  prompt="${prompt//\\H/${SDK_PROMPT_HOSTNAME}}"
  printf '%s' "${prompt}"
}

if [[ -z "${DEVKIT_SYNC_ORIG_PS1:-}" ]]; then
  export DEVKIT_SYNC_ORIG_PS1="$(__devkit_rewrite_prompt_hostname "${PS1:-\u@\h:\w\$ }")"
else
  export DEVKIT_SYNC_ORIG_PS1="$(__devkit_rewrite_prompt_hostname "${DEVKIT_SYNC_ORIG_PS1}")"
fi

export PS1="$(__devkit_rewrite_prompt_hostname "${PS1:-${DEVKIT_SYNC_ORIG_PS1}}")"

echo ""
case "${DEVKIT_SYNC_METHOD}" in
  nfs)
    echo "NFS client mount configured."
    ;;
  rsync)
    echo "NFS client mount was not configured; rsync fallback is active."
    ;;
  *)
    echo "NFS client mount was not configured; no workspace sync method is active."
    ;;
esac
echo "Target: ${DEVKIT_SYNC_TARGET}"

devkit-sync() {
  local sync_scope="${1:-${PWD}}"
  if [[ "${sync_scope}" == "--all" ]]; then
    sync_scope="${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}"
  fi
  case "${DEVKIT_SYNC_METHOD:-nfs}" in
    nfs)
      echo "Sync method: nfs"
      echo "No rsync is needed because the DevKit workspace is mounted from the host."
      return 0
      ;;
    rsync)
      if [[ ! -x "${DEVKIT_RSYNC_HELPER:-/usr/local/bin/devkit-sync-rsync.sh}" ]]; then
        echo "rsync helper not found: ${DEVKIT_RSYNC_HELPER:-/usr/local/bin/devkit-sync-rsync.sh}" >&2
        return 1
      fi
      "${DEVKIT_RSYNC_HELPER}" sync \
        --devkit "${DEVKIT_SYNC_DEVKIT_IP}" \
        --user "${DEVKIT_SYNC_DEVKIT_USER:-sima}" \
        --port "${DEVKIT_SYNC_DEVKIT_PORT:-22}" \
        --local "${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}" \
        --remote "${DEVKIT_RSYNC_REMOTE_ROOT:-/workspace-rsync}" \
        --scope "${sync_scope}" \
        --status-file "${DEVKIT_RSYNC_STATUS_FILE:-${HOME}/.devkit-rsync-status}"
      ;;
    *)
      echo "No workspace sync method is active."
      echo "Use 'dk shell' to connect to the DevKit, then copy files manually or rerun DevKit setup."
      return 1
      ;;
  esac
}

devkit-status() {
  local ssh_status="unknown"
  if ssh -p "${DEVKIT_SYNC_DEVKIT_PORT:-22}" -o BatchMode=yes -o ConnectTimeout=5 "${DEVKIT_SYNC_DEVKIT_USER:-sima}@${DEVKIT_SYNC_DEVKIT_IP}" true >/dev/null 2>&1; then
    ssh_status="reachable"
  else
    ssh_status="not reachable"
  fi

  cat <<EOF
DevKit target       : ${DEVKIT_SYNC_DEVKIT_USER:-sima}@${DEVKIT_SYNC_DEVKIT_IP}:${DEVKIT_SYNC_DEVKIT_PORT:-22}
SSH status          : ${ssh_status}
Sync method         : ${DEVKIT_SYNC_METHOD:-unknown}
Local workspace     : ${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}
Remote workspace    : ${DEVKIT_SYNC_REMOTE_ROOT:-${DEVKIT_SYNC_MOUNT_POINT:-/workspace}}
NFS mount path      : ${DEVKIT_SYNC_NFS_MOUNT_POINT:-${DEVKIT_SYNC_MOUNT_POINT:-/workspace}}
EOF

  if [[ -n "${SIMA_CONTAINER_REGISTRY:-}" && -n "${SIMA_DEVKIT_CONTAINER_REGISTRY:-}" ]]; then
    echo "SDK image registry  : ${SIMA_CONTAINER_REGISTRY}"
    echo "DevKit registry     : ${SIMA_DEVKIT_CONTAINER_REGISTRY}"
  else
    echo "Container registry  : not configured"
  fi

  if [[ -n "${DEVKIT_SYNC_HINT:-}" ]]; then
    echo "Status hint         : ${DEVKIT_SYNC_HINT}"
  fi

  case "${DEVKIT_SYNC_METHOD:-}" in
    rsync)
      if [[ -x "${DEVKIT_RSYNC_HELPER:-/usr/local/bin/devkit-sync-rsync.sh}" ]]; then
        "${DEVKIT_RSYNC_HELPER}" status \
          --devkit "${DEVKIT_SYNC_DEVKIT_IP}" \
          --user "${DEVKIT_SYNC_DEVKIT_USER:-sima}" \
          --port "${DEVKIT_SYNC_DEVKIT_PORT:-22}" \
          --remote "${DEVKIT_RSYNC_REMOTE_ROOT:-/workspace-rsync}" \
          --status-file "${DEVKIT_RSYNC_STATUS_FILE:-${HOME}/.devkit-rsync-status}" || true
      fi
      ;;
    none)
      echo "Workspace sync is not active. 'dk shell' can still be used over SSH."
      ;;
  esac

  echo ""
  if ! command -v insight-network-test >/dev/null 2>&1; then
    echo "Insight reverse path : test helper is not installed" >&2
    return 1
  fi
  insight-network-test
}

devkit-local-sync-scope() {
  local path="$1"
  local root="${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}"
  local rel_path

  case "${path}" in
    "${root}") ;;
    "${root}"/*) ;;
    *)
      printf '%s\n' "${path}"
      return 0
      ;;
  esac

  rel_path="${path#"${root}"}"
  rel_path="${rel_path#/}"
  if [[ -z "${rel_path}" ]]; then
    printf '%s\n' "${root}"
  else
    printf '%s/%s\n' "${root}" "${rel_path%%/*}"
  fi
}

devkit-container-usage() {
  cat >&2 <<'EOF'
Usage:
  dk container setup [--yes]
  dk container deploy <image> [docker-run-options] [-- command [args...]]
  dk container run <image> [docker-run-options] [-- command [args...]]
  dk container pull <image>
  dk container images
  dk container list
  dk container logs <container> [docker-logs-options]
  dk container stop <container>
  dk container remove <container> [docker-rm-options]

Examples:
  dk container setup
  dk container deploy hello-neat:develop --detach --name hello-neat --network host
  dk container run hello-neat:develop --rm -- --help
  dk container logs hello-neat --follow
EOF
}

devkit-container-image-ref() {
  local image="${1:-}"
  local sdk_registry="${SIMA_CONTAINER_REGISTRY:-}"
  local devkit_registry="${SIMA_DEVKIT_CONTAINER_REGISTRY:-}"

  if [[ -z "${devkit_registry}" ]]; then
    echo "The local container registry is not configured for this SDK shell." >&2
    echo "Run 'sima-cli sdk setup --devkit <devkit-ip>', then open a new SDK shell." >&2
    return 2
  fi
  if [[ -z "${image}" || "${image}" == -* || "${image}" == /* || "${image}" == *://* ]]; then
    echo "Invalid container image name: ${image:-<empty>}" >&2
    return 2
  fi

  case "${image}" in
    "${devkit_registry}"/*)
      printf '%s\n' "${image}"
      ;;
    "${sdk_registry}"/*)
      printf '%s/%s\n' "${devkit_registry}" "${image#"${sdk_registry}"/}"
      ;;
    *)
      printf '%s/%s\n' "${devkit_registry}" "${image}"
      ;;
  esac
}

devkit-container-remote() {
  local action="$1"
  shift
  local remote_script=""
  local remote_script_encoded=""
  local remote_command=""
  # The wrapper is evaluated by Bash on the DevKit, not by this shell.
  # shellcheck disable=SC2016
  local remote_wrapper='set -euo pipefail; encoded="${1#x}"; script="$(printf "%s" "${encoded}" | base64 -d; printf .)"; script="${script%?}"; shift; args=(); for encoded in "$@"; do encoded="${encoded#x}"; decoded="$(printf "%s" "${encoded}" | base64 -d; printf .)"; args+=("${decoded%?}"); done; exec bash --noprofile --norc -c "${script}" -- "${args[@]}"'
  local encoded=""
  local detach_stdin=0
  local -a ssh_args=(
    ssh
    -p "${DEVKIT_SYNC_DEVKIT_PORT:-22}"
    -o BatchMode=yes
    -o ConnectTimeout=8
  )
  case "${action}" in
    docker-check|registry-setup|setup)
      detach_stdin=1
      ;;
  esac
  if [[ "${detach_stdin}" == 1 ]]; then
    ssh_args+=(-T -n)
  elif [[ -t 0 && -t 1 ]]; then
    ssh_args+=(-t)
  else
    ssh_args+=(-T)
  fi
  ssh_args+=("${DEVKIT_SYNC_DEVKIT_USER:-sima}@${DEVKIT_SYNC_DEVKIT_IP}")

  # OpenSSH joins remote argv with spaces and asks the login shell to parse the
  # resulting command. Encode the fixed helper and each argument independently
  # so whitespace and shell metacharacters survive that extra parsing step.
  # Supplying the helper through bash -c also leaves SSH stdin attached to the
  # caller, which is required by `docker run -i` and interactive shells.
  local remote_script_path="${DEVKIT_CONTAINER_REMOTE_SCRIPT:-/usr/local/libexec/sima-sdk/devkit-container-remote.sh}"
  if [[ ! -r "${remote_script_path}" && -r "$(dirname "${BASH_SOURCE[0]}")/install-devkit-docker.sh" ]]; then
    remote_script_path="$(dirname "${BASH_SOURCE[0]}")/install-devkit-docker.sh"
  fi
  if [[ ! -r "${remote_script_path}" ]]; then
    echo "DevKit container remote helper not found: ${remote_script_path}" >&2
    return 2
  fi
  remote_script="$(<"${remote_script_path}")"

  remote_script_encoded="$(printf '%s' "${remote_script}" | base64 | tr -d '\n')"
  remote_command="bash --noprofile --norc -c '${remote_wrapper}' -- x${remote_script_encoded}"
  for arg in "${action}" "$@"; do
    encoded="$(printf '%s' "${arg}" | base64 | tr -d '\n')"
    remote_command+=" x${encoded}"
  done
  ssh_args+=("${remote_command}")

  "${ssh_args[@]}"
}

devkit-container-install-docker() {
  local assume_yes="${1:-0}"
  local answer=""
  local existing_status=0
  if devkit-container-remote managed-docker-check; then
    # An existing managed runtime needs no installation or sudo prompt.
    devkit-container-remote setup "${SIMA_DEVKIT_CONTAINER_REGISTRY:-}"
    return $?
  else
    existing_status=$?
    [[ "$existing_status" == 42 ]] || return "$existing_status"
  fi

  if [[ "${assume_yes}" != 1 ]]; then
    if [[ ! -t 0 || ! -t 1 || ! -e /dev/tty ]]; then
      echo "Docker is not ready on the DevKit." >&2
      echo "Run 'dk container setup --yes' to approve Modalix Docker setup." >&2
      return 2
    fi
    cat >/dev/tty <<'EOF'
Docker setup is required to run SDK-built images on the DevKit.
This will reuse a working Docker installation when possible. Otherwise it will
install Docker CE, store Docker and containerd data under /data, enable the
services, and add the DevKit user to the docker group.
EOF
    printf 'Set up Docker on the DevKit now? [y/N]: ' >/dev/tty
    IFS= read -r answer </dev/tty
    case "${answer}" in
      y|Y|yes|YES|Yes) ;;
      *)
        echo "Docker installation skipped." >&2
        return 2
        ;;
    esac
  fi

  devkit-container-remote setup "${SIMA_DEVKIT_CONTAINER_REGISTRY:-}"
}

devkit-container-remote-with-setup() {
  local status=0
  if devkit-container-remote docker-check; then
    :
  else
    status=$?
    if [[ "${status}" -ne 42 ]]; then
      return "${status}"
    fi
    if devkit-container-install-docker; then
      :
    else
      status=$?
      return "${status}"
    fi
  fi
  devkit-container-remote "$@"
}

devkit-container-ensure-registry() {
  if [[ -z "${SIMA_DEVKIT_CONTAINER_REGISTRY:-}" ]]; then
    devkit-container-image-ref "registry-check" >/dev/null || return $?
  fi
  devkit-container-remote-with-setup registry-setup "${SIMA_DEVKIT_CONTAINER_REGISTRY}"
}

devkit-container() {
  local action="${1:-}"
  if [[ -z "${action}" || "${action}" == "help" || "${action}" == "--help" || "${action}" == "-h" ]]; then
    devkit-container-usage
    return 0
  fi
  shift

  case "${action}" in
    setup)
      if [[ $# -gt 1 || ( $# -eq 1 && "$1" != --yes ) ]]; then
        devkit-container-usage
        return 2
      fi
      if [[ "${1:-}" == --yes ]]; then
        devkit-container-install-docker 1
      else
        devkit-container-install-docker
      fi
      ;;
    deploy|run|pull)
      if [[ $# -lt 1 ]]; then
        devkit-container-usage
        return 2
      fi
      local image
      image="$(devkit-container-image-ref "$1")" || return $?
      shift
      if [[ "${action}" == deploy || "${action}" == pull ]]; then
        devkit-container-ensure-registry || return $?
      fi
      printf '[DevKit] container %s: %s\n' "${action}" "${image}"
      devkit-container-remote-with-setup "${action}" "${image}" "$@"
      ;;
    images)
      devkit-container-ensure-registry || return $?
      devkit-container-remote-with-setup images "${SIMA_DEVKIT_CONTAINER_REGISTRY}"
      ;;
    list)
      devkit-container-remote-with-setup list
      ;;
    logs|stop|remove|rm)
      if [[ $# -lt 1 ]]; then
        devkit-container-usage
        return 2
      fi
      if [[ "${action}" == "rm" ]]; then
        action="remove"
      fi
      devkit-container-remote-with-setup "${action}" "$@"
      ;;
    *)
      echo "Unknown dk container command: ${action}" >&2
      devkit-container-usage
      return 2
      ;;
  esac
}

# Run a local /workspace binary or Python script on the paired DevKit.
devkit-run() {
  if [[ $# -lt 1 ]]; then
    echo "Usage: devkit-run <local-executable-path|shell> [args...]" >&2
    return 2
  fi

  local local_path="$1"
  shift

  if [[ "${local_path}" == "shell" ]]; then
    local -a ssh_args=(
      ssh
      -p "${DEVKIT_SYNC_DEVKIT_PORT}"
      -o BatchMode=yes -o ConnectTimeout=8 \
    )
    if [[ $# -eq 0 && -t 0 && -t 1 ]]; then
      ssh_args+=(-t)
    fi
    ssh_args+=("${DEVKIT_SYNC_DEVKIT_USER:-sima}@${DEVKIT_SYNC_DEVKIT_IP}")
    ssh_args+=("$@")
    "${ssh_args[@]}"
    return $?
  fi

  if [[ "${DEVKIT_SYNC_METHOD:-nfs}" == "none" ]]; then
    echo "No workspace sync method is active; cannot map ${local_path} to the DevKit." >&2
    echo "Use 'dk shell' to connect, or manually copy files to the DevKit." >&2
    return 2
  fi

  if [[ "${local_path}" != /* ]]; then
    local_path="$(pwd)/${local_path}"
  fi

  if [[ ! -f "${local_path}" ]]; then
    echo "Not found: ${local_path}" >&2
    return 2
  fi

  local is_python="0"
  if [[ "${local_path}" == *.py ]]; then
    is_python="1"
  fi

  if [[ "${is_python}" != "1" ]]; then
    local ftype
    ftype="$(file -b "${local_path}" 2>/dev/null || true)"
    if [[ "${ftype}" != *"aarch64"* && "${ftype}" != *"ARM aarch64"* && "${ftype}" != *"ARM64"* ]]; then
      echo "Refusing to run non-ARM64 binary: ${local_path}" >&2
      echo "Detected type: ${ftype}" >&2
      return 2
    fi
  fi

  case "${local_path}" in
    "${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}"/*) ;;
    *)
      echo "Path must be inside ${DEVKIT_SYNC_LOCAL_ROOT:-/workspace} so DevKit can access it via ${DEVKIT_SYNC_METHOD:-nfs}." >&2
      return 2
      ;;
  esac

  local rel remote_path remote_cwd pyneat_activate
  rel="${local_path#"${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}/"}"
  remote_path="${DEVKIT_SYNC_REMOTE_ROOT:-${DEVKIT_SYNC_MOUNT_POINT}}/${rel}"
  remote_path="${remote_path//\/\//\/}"
  local host_pwd remote_args arg local_sync_scope
  host_pwd="$(pwd)"
  case "${host_pwd}" in
    "${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}"/*)
      remote_cwd="${DEVKIT_SYNC_REMOTE_ROOT:-${DEVKIT_SYNC_MOUNT_POINT}}/${host_pwd#"${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}/"}"
      remote_cwd="${remote_cwd//\/\//\/}"
      ;;
    "${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}")
      remote_cwd="${DEVKIT_SYNC_REMOTE_ROOT:-${DEVKIT_SYNC_MOUNT_POINT}}"
      ;;
    *)
      remote_cwd="$(dirname "${remote_path}")"
      ;;
  esac
  pyneat_activate="${DEVKIT_PYNEAT_ACTIVATE:-__NONE__}"

  local_sync_scope="$(devkit-local-sync-scope "${local_path}")"
  if [[ "${DEVKIT_SYNC_METHOD:-nfs}" == "rsync" ]]; then
    local cwd_sync_scope
    cwd_sync_scope="$(devkit-local-sync-scope "${host_pwd}")"
    if [[ "${cwd_sync_scope}" != "${local_sync_scope}" ]]; then
      remote_cwd="$(dirname "${remote_path}")"
    fi
  fi
  remote_args=("${remote_path}" "${pyneat_activate}" "${remote_cwd}" "${DEVKIT_SYNC_METHOD:-nfs}")

  normalize_devkit_host_path() {
    local input="$1"
    local part
    local -a parts=()
    local -a normalized_parts=()

    if [[ "${input}" != /* ]]; then
      input="${host_pwd}/${input}"
    fi

    IFS='/' read -r -a parts <<< "${input#/}"
    for part in "${parts[@]}"; do
      case "${part}" in
        ""|".")
          continue
          ;;
        "..")
          if (( ${#normalized_parts[@]} > 0 )); then
            unset 'normalized_parts[${#normalized_parts[@]}-1]'
          fi
          ;;
        *)
          normalized_parts+=("${part}")
          ;;
      esac
    done

    if (( ${#normalized_parts[@]} == 0 )); then
      printf '/\n'
      return 0
    fi

    local joined
    printf -v joined '%s/' "${normalized_parts[@]}"
    printf '/%s\n' "${joined%/}"
  }

  map_devkit_arg_path() {
    local raw="$1"
    local prefix=""
    local value="${raw}"
    local normalized=""
    local looks_like_path="0"

    case "${raw}" in
      --*=*)
        prefix="${raw%%=*}="
        value="${raw#*=}"
        ;;
    esac

    case "${value}" in
      ""|"-"|--*|http://*|https://*|rtsp://*|rtmp://*|udp://*|tcp://*|file://*)
        printf '%s\n' "${raw}"
        return 0
        ;;
    esac

    case "${value}" in
      /*|./*|../*|*/*)
        looks_like_path="1"
        ;;
    esac

    if [[ "${looks_like_path}" == "1" ]]; then
      normalized="$(normalize_devkit_host_path "${value}")"
    elif [[ -e "${host_pwd}/${value}" ]]; then
      normalized="$(normalize_devkit_host_path "${value}")"
    else
      printf '%s\n' "${raw}"
      return 0
    fi

    if [[ -n "${DEVKIT_RUN_DEBUG:-}" ]]; then
      printf "%b[DevKit][debug]%b host_pwd=%q raw=%q normalized=%q\n" \
        "${c_out:-}" "${c_reset:-}" "${host_pwd}" "${raw}" "${normalized}" >&2
    fi

    case "${normalized}" in
      "${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}")
        local mapped
        local arg_sync_scope
        arg_sync_scope="$(devkit-local-sync-scope "${normalized}")"
        if [[ "${DEVKIT_SYNC_METHOD:-nfs}" == "rsync" && "${arg_sync_scope}" != "${local_sync_scope}" ]]; then
          echo "Mapped argument ${normalized} is outside the synced root ${local_sync_scope}." >&2
          echo "When rsync fallback is active, keep files needed by dk under the same top-level workspace folder as ${local_path}." >&2
          return 2
        fi
        mapped="${DEVKIT_SYNC_REMOTE_ROOT:-${DEVKIT_SYNC_MOUNT_POINT}}"
        mapped="${mapped//\/\//\/}"
        printf '%s%s\n' "${prefix}" "${mapped}"
        ;;
      "${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}"/*)
        local mapped
        local arg_sync_scope
        arg_sync_scope="$(devkit-local-sync-scope "${normalized}")"
        if [[ "${DEVKIT_SYNC_METHOD:-nfs}" == "rsync" && "${arg_sync_scope}" != "${local_sync_scope}" ]]; then
          echo "Mapped argument ${normalized} is outside the synced root ${local_sync_scope}." >&2
          echo "When rsync fallback is active, keep files needed by dk under the same top-level workspace folder as ${local_path}." >&2
          return 2
        fi
        mapped="${DEVKIT_SYNC_REMOTE_ROOT:-${DEVKIT_SYNC_MOUNT_POINT}}/${normalized#"${DEVKIT_SYNC_LOCAL_ROOT:-/workspace}/"}"
        mapped="${mapped//\/\//\/}"
        printf '%s%s\n' "${prefix}" "${mapped}"
        ;;
      *)
        printf '%s\n' "${raw}"
        ;;
    esac
  }

  local mapped_arg
  for arg in "$@"; do
    mapped_arg="$(map_devkit_arg_path "${arg}")" || return $?
    remote_args+=("${mapped_arg}")
  done

  if [[ "${DEVKIT_SYNC_METHOD:-nfs}" == "rsync" ]]; then
    case "${DEVKIT_RSYNC_AUTO_SYNC:-ON}" in
      OFF|off|0|false|FALSE|no|NO)
        ;;
      *)
        if ! devkit-sync "${local_path}"; then
          echo "rsync fallback sync failed; not running remote command." >&2
          return 1
        fi
        ;;
    esac
  fi

  local c_out="" c_stderr="" c_reset=""
  if [[ -t 1 ]]; then
    c_out=$'\033[1;36m'
    c_stderr=$'\033[1;33m'
    c_reset=$'\033[0m'
  fi

  printf "%b[DevKit]%b executing remotely on %s@%s:%s -> %s\n" \
    "${c_out}" "${c_reset}" "${DEVKIT_SYNC_DEVKIT_USER}" "${DEVKIT_SYNC_DEVKIT_IP}" "${DEVKIT_SYNC_DEVKIT_PORT}" "${remote_path}"
  printf "%b[DevKit]%b cwd: %s\n" "${c_out}" "${c_reset}" "${remote_cwd}"
  printf "%b[DevKit]%b argv:" "${c_out}" "${c_reset}"
  for arg in "${remote_args[@]}"; do
    printf " %q" "${arg}"
  done
  printf "\n"

  cleanup_remote_target() {
    ssh -p "${DEVKIT_SYNC_DEVKIT_PORT}" \
      -o BatchMode=yes -o ConnectTimeout=5 \
      "${DEVKIT_SYNC_DEVKIT_USER}@${DEVKIT_SYNC_DEVKIT_IP}" \
      bash --noprofile --norc -s -- "${remote_path}" >/dev/null 2>&1 <<'EOS_KILL'
set -euo pipefail
target="$1"
base="$(basename "${target}")"
pkill -TERM -f "${target}" >/dev/null 2>&1 || true
pkill -TERM -f "python3 ${target}" >/dev/null 2>&1 || true
pkill -TERM -f "${base}" >/dev/null 2>&1 || true
sleep 1
pkill -KILL -f "${target}" >/dev/null 2>&1 || true
pkill -KILL -f "python3 ${target}" >/dev/null 2>&1 || true
pkill -KILL -f "${base}" >/dev/null 2>&1 || true
EOS_KILL
  }
  __devkit_interrupted=0
  __devkit_on_interrupt() {
    __devkit_interrupted=1
    cleanup_remote_target
  }
  trap __devkit_on_interrupt INT TERM

  ssh -T -p "${DEVKIT_SYNC_DEVKIT_PORT}" \
    -o BatchMode=yes -o ConnectTimeout=8 \
    "${DEVKIT_SYNC_DEVKIT_USER}@${DEVKIT_SYNC_DEVKIT_IP}" \
    bash --noprofile --norc -s -- "${remote_args[@]}" \
    > >(while IFS= read -r line; do printf "%b[DEVKIT][STDOUT]%b %s\n" "${c_out}" "${c_reset}" "${line}"; done) \
    2> >(while IFS= read -r line; do printf "%b[DEVKIT][STDERR]%b %s\n" "${c_stderr}" "${c_reset}" "${line}" >&2; done) <<'EOS'
# Keep TTY for reliable Ctrl+C forwarding, but suppress verbose/xtrace shell echo.
set +x +v
set -euo pipefail
unset PROMPT_COMMAND
PS1=
__tty_echo_disabled=0
if [[ -t 0 ]]; then
  stty -echo >/dev/null 2>&1 || true
  __tty_echo_disabled=1
fi
__restore_tty() {
  if [[ "${__tty_echo_disabled}" -eq 1 ]]; then
    stty echo >/dev/null 2>&1 || true
  fi
}
trap __restore_tty EXIT INT TERM HUP
target="${1:?missing target path}"
pyneat_activate="${2-}"
remote_cwd="${3-}"
sync_method="${4:-nfs}"
if [[ "${pyneat_activate}" == "__NONE__" ]]; then
  pyneat_activate=""
fi
if [[ $# -ge 4 ]]; then
  shift 4
else
  shift 1
fi

ensure_target_ready() {
  local p="$1"
  [[ -e "${p}" ]] && return 0

  local mount_root seg
  seg="$(printf "%s" "${p#/}" | cut -d/ -f1)"
  mount_root="/${seg}"

  # Best effort: ask watchdog to recover stale NFS mount.
  if [[ "${sync_method}" == "nfs" ]] && command -v sudo >/dev/null 2>&1 && sudo -n true >/dev/null 2>&1; then
    sudo systemctl start devkit-nfs-watchdog.service >/dev/null 2>&1 || true
  fi
  sleep 1
  [[ -e "${p}" ]] && return 0

  echo "ERROR: target not accessible on DevKit: ${p}" >&2
  mount | grep " ${mount_root} " >&2 || true
  return 1
}

ensure_target_ready "${target}"
if [[ -n "${remote_cwd}" ]]; then
  ensure_target_ready "${remote_cwd}"
  cd "${remote_cwd}"
fi

prepare_command() {
  if [[ "${target}" == *.py ]]; then
    script_args=("$@")
    activated="0"
    if [[ -n "${pyneat_activate}" && -f "${pyneat_activate}" ]]; then
      # shellcheck source=/dev/null
      source "${pyneat_activate}"
      activated="1"
    else
      for candidate in \
        "/media/nvme/pyneat/bin/activate" \
        "${HOME}/pyneat/bin/activate" \
        "${HOME}/.pyneat/bin/activate" \
        "/opt/pyneat/bin/activate" \
        "/opt/sima/pyneat/bin/activate" \
        "/opt/sima.ai/pyneat/bin/activate"; do
        if [[ -f "${candidate}" ]]; then
          # shellcheck source=/dev/null
          source "${candidate}"
          activated="1"
          break
        fi
      done
    fi
    if [[ "${activated}" != "1" ]]; then
      echo "WARNING: pyneat activate script not found; running python3 without pyneat env" >&2
    fi
    # Some activation scripts consume/shift positional parameters; restore them.
    set -- "${script_args[@]}"
    CMD=(python3 "${target}" "$@")
    return 0
  fi

  chmod +x "${target}"
  CMD=("${target}" "$@")
}

CMD=()
prepare_command "$@"
# Run in foreground so Ctrl+C/SIGINT from SSH is delivered to the actual target.
exec "${CMD[@]}"
EOS
  rc=$?
  if [[ "${__devkit_interrupted}" -eq 1 || "${rc}" -eq 130 || "${rc}" -eq 143 || "${rc}" -eq 255 ]]; then
    cleanup_remote_target
  fi
  trap - INT TERM
  return "${rc}"
}

# Short-hand for remote execution: dk <path> [args...]
unalias dk >/dev/null 2>&1 || true
dk() {
  if [[ $# -lt 1 ]]; then
    echo "Usage: dk <local-executable-path|shell|sync|status|container> [args...]" >&2
    return 0
  fi
  case "$1" in
    sync)
      shift
      devkit-sync "$@"
      return $?
      ;;
    status)
      shift
      devkit-status "$@"
      return $?
      ;;
    container)
      shift
      devkit-container "$@"
      return $?
      ;;
  esac
  devkit-run "$@"
}

# Persist session helpers for future container shells.
_persist_file="${HOME}/.devkit-sync.rc"
__devkit_persist_export() {
  local name="$1"
  local value="${!name-}"
  printf 'export %s=%q\n' "${name}" "${value}"
}
{
  __devkit_persist_export DEVKIT_SYNC_TARGET
  __devkit_persist_export DEVKIT_SYNC_METHOD
  __devkit_persist_export DEVKIT_SYNC_DEVKIT_IP
  __devkit_persist_export CONTAINER_HOST_IP
  __devkit_persist_export DEVKIT_SYNC_MOUNT_POINT
  __devkit_persist_export DEVKIT_SYNC_NFS_MOUNT_POINT
  __devkit_persist_export DEVKIT_SYNC_LOCAL_ROOT
  __devkit_persist_export DEVKIT_SYNC_REMOTE_ROOT
  __devkit_persist_export DEVKIT_SYNC_DEVKIT_USER
  __devkit_persist_export DEVKIT_SYNC_DEVKIT_PORT
  __devkit_persist_export DEVKIT_RSYNC_REMOTE_ROOT
  __devkit_persist_export DEVKIT_RSYNC_HELPER
  __devkit_persist_export DEVKIT_SYNC_HINT
  __devkit_persist_export SIMA_CONTAINER_REGISTRY
  __devkit_persist_export SIMA_DEVKIT_CONTAINER_REGISTRY
  __devkit_persist_export SDK_RELEASE_REF
  __devkit_persist_export SDK_PROMPT_REF
  __devkit_persist_export SDK_IMAGE_BRANCH
  __devkit_persist_export SDK_IMAGE_TAG
  __devkit_persist_export SDK_PROMPT_HOSTNAME
  __devkit_persist_export DEVKIT_PROMPT_DIRTRIM
  echo 'export PROMPT_DIRTRIM="${DEVKIT_PROMPT_DIRTRIM}"'
  echo 'export DEVKIT_SYNC_PROMPT_PREFIX="\[\e[1;32m\][DevKit ${DEVKIT_SYNC_TARGET}]\[\e[0m\] "'
  echo '__devkit_rewrite_prompt_hostname() {'
  echo '  local prompt="${1-}"'
  echo '  prompt="${prompt//\\h/${SDK_PROMPT_HOSTNAME}}"'
  echo '  prompt="${prompt//\\H/${SDK_PROMPT_HOSTNAME}}"'
  echo '  printf "%s" "${prompt}"'
  echo '}'
  echo '__devkit_apply_prompt() {'
  echo '  local marker="[DevKit ${DEVKIT_SYNC_TARGET}]"'
  echo '  if [[ -z "${DEVKIT_SYNC_ORIG_PS1:-}" ]]; then'
  echo '    if [[ "${PS1:-}" == *"${marker}"* ]]; then'
  echo '      DEVKIT_SYNC_ORIG_PS1="$(__devkit_rewrite_prompt_hostname "${PS1#*] }")"'
  echo '    else'
  echo '      DEVKIT_SYNC_ORIG_PS1="$(__devkit_rewrite_prompt_hostname "${PS1:-\u@\h:\w\$ }")"'
  echo '    fi'
  echo '    export DEVKIT_SYNC_ORIG_PS1'
  echo '  else'
  echo '    DEVKIT_SYNC_ORIG_PS1="$(__devkit_rewrite_prompt_hostname "${DEVKIT_SYNC_ORIG_PS1}")"'
  echo '    export DEVKIT_SYNC_ORIG_PS1'
  echo '  fi'
  echo '  if [[ "${PS1:-}" != "${DEVKIT_SYNC_PROMPT_PREFIX}"* ]]; then'
  echo '    export PS1="${DEVKIT_SYNC_PROMPT_PREFIX}${DEVKIT_SYNC_ORIG_PS1}"'
  echo '  fi'
  echo '}'
  echo '__devkit_apply_prompt'
  declare -f devkit-sync
  declare -f devkit-status
  declare -f devkit-local-sync-scope
  declare -f devkit-container-usage
  declare -f devkit-container-image-ref
  declare -f devkit-container-remote
  declare -f devkit-container-install-docker
  declare -f devkit-container-remote-with-setup
  declare -f devkit-container-ensure-registry
  declare -f devkit-container
  declare -f devkit-run
  echo 'unalias dk >/dev/null 2>&1 || true'
  declare -f dk
} > "${_persist_file}"

if ! grep -qF 'source ~/.devkit-sync.rc' "${HOME}/.bashrc"; then
  if [[ -f "${HOME}/.bashrc" && ! -f "${HOME}/.bashrc.pre-devkit-sync.bak" ]]; then
    cp -p "${HOME}/.bashrc" "${HOME}/.bashrc.pre-devkit-sync.bak"
  fi
  cat >> "${HOME}/.bashrc" <<'EOF'
if [ -f ~/.devkit-sync.rc ]; then
  source ~/.devkit-sync.rc
fi
EOF
fi

if [[ ! -f "${HOME}/.bash_profile" ]]; then
  touch "${HOME}/.bash_profile"
fi

if [[ -f "${HOME}/.bash_profile" && ! -f "${HOME}/.bash_profile.pre-devkit-sync.bak" ]]; then
  cp -p "${HOME}/.bash_profile" "${HOME}/.bash_profile.pre-devkit-sync.bak"
fi

if ! grep -qF '# >>> devkit-sync profile >>>' "${HOME}/.bash_profile"; then
  cat >> "${HOME}/.bash_profile" <<'EOF'
# >>> devkit-sync profile >>>
if [ -f ~/.bashrc ]; then
  source ~/.bashrc
fi
# <<< devkit-sync profile <<<
EOF
fi

if [[ "$(id -u)" -eq 0 ]]; then
  while IFS=: read -r _user _passwd _uid _gid _gecos _home _shell; do
    [[ "${_uid}" != "0" ]] || continue
    [[ "${_home}" == /home/* && -d "${_home}" ]] || continue
    [[ "${_shell}" == */bash || "${_shell}" == */sh ]] || continue

    install -o "${_uid}" -g "${_gid}" -m 0644 "${_persist_file}" "${_home}/.devkit-sync.rc"
    install -o "${_uid}" -g "${_gid}" -m 0700 -d "${_home}/.ssh"
    if [[ -f "${HOME}/.ssh/id_ed25519" ]]; then
      install -o "${_uid}" -g "${_gid}" -m 0600 "${HOME}/.ssh/id_ed25519" "${_home}/.ssh/id_ed25519"
    fi
    if [[ -f "${HOME}/.ssh/id_ed25519.pub" ]]; then
      install -o "${_uid}" -g "${_gid}" -m 0644 "${HOME}/.ssh/id_ed25519.pub" "${_home}/.ssh/id_ed25519.pub"
    fi
    if [[ -f "${HOME}/.ssh/known_hosts" ]]; then
      install -o "${_uid}" -g "${_gid}" -m 0600 "${HOME}/.ssh/known_hosts" "${_home}/.ssh/known_hosts"
    fi

    touch "${_home}/.bashrc"
    chown "${_uid}:${_gid}" "${_home}/.bashrc"
    if ! grep -qF 'source ~/.devkit-sync.rc' "${_home}/.bashrc"; then
      cat >> "${_home}/.bashrc" <<'EOF'
if [ -f ~/.devkit-sync.rc ]; then
  source ~/.devkit-sync.rc
fi
EOF
      chown "${_uid}:${_gid}" "${_home}/.bashrc"
    fi

    touch "${_home}/.bash_profile"
    chown "${_uid}:${_gid}" "${_home}/.bash_profile"
    if ! grep -qF '# >>> devkit-sync profile >>>' "${_home}/.bash_profile"; then
      cat >> "${_home}/.bash_profile" <<'EOF'
# >>> devkit-sync profile >>>
if [ -f ~/.bashrc ]; then
  source ~/.bashrc
fi
# <<< devkit-sync profile <<<
EOF
      chown "${_uid}:${_gid}" "${_home}/.bash_profile"
    fi
  done < /etc/passwd
fi

copy_insight_port_map_to_devkit "${DEVKIT_SYNC_DEVKIT_USER}" "${DEVKIT_SYNC_DEVKIT_IP}" "${DEVKIT_SYNC_DEVKIT_PORT}"

echo "Persisted DevKit shell helpers to ${_persist_file} (auto-loaded by ~/.bashrc and ~/.bash_profile)."

# Restart neat-insight so it (and the vf WebRTC viewer it spawns) re-read the
# refreshed CONTAINER_HOST_IP via the supervisor wrapper, and the Insight URL /
# iceHost track this (re-)point. Best-effort, and only when the host IP actually
# changed so we don't tear down active sessions on a no-op re-source. Skipped on
# images without Insight (insight-admin / supervisord absent).
__devkit_refresh_neat_insight() {
  command -v insight-admin >/dev/null 2>&1 || return 0  # no Insight on this image
  # Need at least one of the IPs neat-insight surfaces.
  [[ -n "${_HOST_IP:-}" || -n "${_DEVKIT_IP:-}" ]] || return 0

  # Restart only when the advertised host IP (CONTAINER_HOST_IP -- the Insight
  # URL / WebRTC iceHost) OR the active DevKit IP (DEVKIT_SYNC_DEVKIT_IP -- shown
  # in the Insight UI and used by the webssh shell) differs from what neat-insight
  # is *currently* advertising. A re-point can change one without the other (e.g.
  # a different DevKit on the same subnet keeps the host IP).
  #
  # Read the running neat-insight's launch environment -- it holds the values
  # the wrapper exported at its last start, i.e. exactly what is live now.
  # If it already matches, skip (don't tear down active sessions). If neat-insight
  # isn't running, fall through and (re)start.
  local pid env_file applied_host applied_devkit
  pid="$(pgrep -f 'neat-insight( |$)' 2>/dev/null | head -1)"
  if [[ -n "${pid}" ]]; then
    env_file="/proc/${pid}/environ"
    if [[ -r "${env_file}" ]]; then
      applied_host="$(tr '\0' '\n' < "${env_file}" | sed -n 's/^CONTAINER_HOST_IP=//p' | head -1)"
      applied_devkit="$(tr '\0' '\n' < "${env_file}" | sed -n 's/^DEVKIT_SYNC_DEVKIT_IP=//p' | head -1)"
      [[ "${applied_host}" == "${_HOST_IP:-}" && "${applied_devkit}" == "${_DEVKIT_IP:-}" ]] && return 0
    fi
  fi

  # Best-effort: insight-admin restart fails cleanly if supervisord isn't up. We
  # do NOT gate on `insight-admin status` -- that checks neat-insight's RUNNING
  # state (non-zero during STARTING/BACKOFF/FATAL) and would wrongly skip.
  echo "Refreshing neat-insight (host IP ${_HOST_IP:-<unset>}, DevKit ${_DEVKIT_IP:-<unset>})..."
  insight-admin restart >/dev/null 2>&1 || true
}
__devkit_refresh_neat_insight

_c_ok="" _c_rst=""
if [[ -t 1 ]]; then
  _c_ok=$'\033[1;32m'
  _c_rst=$'\033[0m'
fi
cat <<EOF
${_c_ok}
============================================================
  DevKit Connected
============================================================
  DevKit target : ${DEVKIT_SYNC_DEVKIT_USER}@${DEVKIT_SYNC_DEVKIT_IP}:${DEVKIT_SYNC_DEVKIT_PORT}
  Sync method   : ${DEVKIT_SYNC_METHOD}
  Remote path   : ${DEVKIT_SYNC_REMOTE_ROOT}
  Host export   : ${_HOST_IP}:${_HOST_EXPORT_PATH}
EOF
case "${DEVKIT_SYNC_METHOD}" in
  nfs|rsync)
    cat <<EOF
  You can now run DevKit binaries from this SDK shell:
    dk /workspace/<path-to-arm64-binary> [args...]
  Or connect to a DevKit shell directly:
    dk shell
  Check sync status:
    dk status
EOF
    ;;
  *)
    cat <<EOF
  Workspace sync is not active. You can still connect to a DevKit shell:
    dk shell
  Check sync status:
    dk status
EOF
    ;;
esac
if [[ -n "${SIMA_DEVKIT_CONTAINER_REGISTRY:-}" ]]; then
  cat <<EOF
  Deploy an SDK-built container image:
    dk container deploy <image>:<tag> --detach --name <container-name>
EOF
fi
cat <<EOF
============================================================
${_c_rst}
EOF
