#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEVKIT_SH_FUNCTIONS_ONLY=1 source "${ROOT_DIR}/scripts/devkit.sh"
tmpdir="$(mktemp -d)"
trap 'rm -rf "$tmpdir"' EXIT
export TEST_NFS_STATE="$tmpdir/state" TEST_NFS_CALLS="$tmpdir/calls"
export TEST_GIT_CALLS="$tmpdir/git-calls"
export TEST_HELPER_PATH=/workspace TEST_PROBE=0 TEST_MOUNT_FAIL=0 TEST_REUSE_RESULT=10
# Execute the actual remote shell program, replacing only SSH and privileged IO.
timeout() { shift 2; "$@"; }
ssh() {
  local command="${!#}"
  if [[ "$command" == *'helper=/usr/local/sbin/kerrigan-sdk-nfs;'* ]]; then
    if [[ -n "${TEST_PROBE_RESULTS:-}" ]]; then
      local calls=0
      local -a results
      [[ ! -f "$tmpdir/probe-count" ]] || read -r calls < "$tmpdir/probe-count"
      read -r -a results <<< "$TEST_PROBE_RESULTS"
      printf '%s\n' "$((calls + 1))" > "$tmpdir/probe-count"
      return "${results[calls]:?unexpected extra probe}"
    fi
    return "$TEST_PROBE"
  fi
  if [[ "$command" == 'bash -s -- '* ]]; then
    bash -c "$command"
  else
    # The unmanaged flow sends bash, -s and its arguments separately.
    cat > /dev/null
    touch "${TEST_NFS_STATE}.unmanaged"
  fi
}
sudo() {
  printf '%s\n' "$*" >> "$TEST_NFS_CALLS"
  [[ "$1" == -n && "$2" == /usr/local/sbin/kerrigan-sdk-nfs ]] || return 99
  case "$3" in
    mount)
      [[ "$TEST_MOUNT_FAIL" == 0 ]] || return 1
      [[ "$4" == --source && "$6" == --version && "$7" =~ ^[34]$ ]] || return 98
      printf '%s' "$5" > "$TEST_NFS_STATE" ;;
    status)
      python3 - <<'PY'
import json,os,pathlib
p=pathlib.Path(os.environ['TEST_NFS_STATE']); target=os.environ['TEST_HELPER_PATH']
print(json.dumps({'mount_point':target,'managed':p.exists(), 'mount':
 {'source':p.read_text(),'fstype':'nfs','target':target} if p.exists() else None}))
PY
      ;;
    *) return 97 ;;
  esac
}
# The checker itself is exercised with filesystem/process fixtures in Python.
# Here drive its return contract while executing the production remote shell.
python3() {
  if [[ "$#" == 2 && "$1" == - && "$2" == *:* ]]; then
    cat > /dev/null
    return "$TEST_REUSE_RESULT"
  fi
  command python3 "$@"
}
export -f python3
# Git is optional to pairing. Fail if the remote mount path tries to read or
# change the user's Git configuration, including broad safe.directory entries.
git() { printf '%s\n' "$*" >> "$TEST_GIT_CALLS"; return 93; }
export -f ssh sudo git
expect_probe() {
  local TEST_PROBE_RESULTS="$1" expected_status="$2" expected_calls="$3" rc=0
  rm -f "$tmpdir/probe-count"
  check_remote_kerrigan_nfs sima example 22 2> "$tmpdir/probe-error" || rc=$?
  [[ $rc == "$expected_status" && "$(cat "$tmpdir/probe-count")" == "$expected_calls" ]]
}
expect_probe '0' 0 1
expect_probe '44' 1 1
expect_probe '45' 2 1
grep -Fq 'appears Kerrigan-managed' "$tmpdir/probe-error"
grep -Fq 'no longer managed' "$tmpdir/probe-error"
for first_failure in 124 255; do
  expect_probe "$first_failure 0" 0 2
  expect_probe "$first_failure 44" 1 2
  expect_probe "$first_failure 45" 2 2
  expect_probe "$first_failure $first_failure" 2 2
  grep -Fq 'after 2 attempts' "$tmpdir/probe-error"
  grep -Fq 'no fallback to unrestricted sudo' "$tmpdir/probe-error"
done
for terminal_failure in 1 125 127; do
  expect_probe "$terminal_failure" 2 1
  grep -Fq "exit status $terminal_failure" "$tmpdir/probe-error"
done
check_remote_kerrigan_nfs sima example 22
TEST_PROBE=44; rc=0; check_remote_kerrigan_nfs sima example 22 || rc=$?
[[ $rc == 1 ]]
for TEST_PROBE in 45 255 124; do
  rc=0; check_remote_kerrigan_nfs sima example 22 || rc=$?
  [[ $rc == 2 ]]
done
TEST_PROBE=0
mount_kerrigan_sdk_workspace sima example 22 10.252.1.1 /export 3
[[ "$(cat "$TEST_NFS_STATE")" == 10.252.1.1:/export ]]
rm "$TEST_NFS_STATE"
TEST_HELPER_PATH=/mnt/kerrigan-sdk
if mount_kerrigan_sdk_workspace sima example 22 10.252.1.1 /export 4; then
  echo 'old helper path was accepted' >&2; exit 1
fi
[[ ! -f "$TEST_NFS_STATE" ]]
TEST_HELPER_PATH=/workspace; TEST_MOUNT_FAIL=1
if mount_kerrigan_sdk_workspace sima example 22 10.252.1.1 /export 4; then
  echo 'helper rejection was ignored' >&2; exit 1
fi
[[ ! -f "$TEST_NFS_STATE" ]]
# Export strings must remain a single argument through SSH's shell boundary.
TEST_MOUNT_FAIL=0
mount_kerrigan_sdk_workspace sima example 22 10.252.1.1 '/export;touch INJECTION' 4
[[ "$(cat "$TEST_NFS_STATE")" == '10.252.1.1:/export;touch INJECTION' ]]
[[ ! -f INJECTION ]]
# Exercise the production pairing decision block too: only a genuinely absent
# helper may reach the existing general-sudo / Neat / unmanaged-NFS path.
python3 - "$ROOT_DIR/scripts/devkit.sh" "$tmpdir/pairing.sh" <<'PYBLOCK'
from pathlib import Path
import sys
source=Path(sys.argv[1]).read_text()
start=source.index('_KERRIGAN_NFS=0\n')
end=source.index('_SYNC_METHOD="none"',start)
Path(sys.argv[2]).write_text(source[start:end])
PYBLOCK
check_remote_passwordless_sudo() { touch "${TEST_NFS_STATE}.sudo"; return 0; }
sync_neat_framework_to_devkit() { touch "${TEST_NFS_STATE}.neat"; return 0; }
_DEVKIT_USER=sima _DEVKIT_IP=example _DEVKIT_PORT=22
_HOST_IP=10.252.1.1 _HOST_EXPORT_PATH=/export _HOST_PLATFORM=darwin
_NFS_OPTS=vers=3 _c_error='' _c_reset='' _DEFAULT_MOUNT_PATH=/custom
devkit_sync_noninteractive() { return 0; }
for TEST_PROBE in 0 44 45 255 124; do
  rm -f "$TEST_NFS_STATE" "${TEST_NFS_STATE}.sudo" "${TEST_NFS_STATE}.neat" "${TEST_NFS_STATE}.unmanaged"
  TEST_HELPER_PATH=/workspace TEST_MOUNT_FAIL=0 _MOUNT_POINT=/custom
  rc=0
  (source "$tmpdir/pairing.sh"; exit $?) > "$tmpdir/pairing.log" 2>&1 || rc=$?
  case "$TEST_PROBE" in
    0)
      [[ $rc == 0 && -f "$TEST_NFS_STATE" ]]
      [[ ! -e "${TEST_NFS_STATE}.sudo" && ! -e "${TEST_NFS_STATE}.neat" && ! -e "${TEST_NFS_STATE}.unmanaged" ]]
      ;;
    44)
      [[ $rc == 0 && ! -e "$TEST_NFS_STATE" ]]
      [[ -e "${TEST_NFS_STATE}.sudo" && -e "${TEST_NFS_STATE}.neat" && -e "${TEST_NFS_STATE}.unmanaged" ]]
      ;;
    *)
      [[ $rc != 0 && ! -e "$TEST_NFS_STATE" ]]
      [[ ! -e "${TEST_NFS_STATE}.sudo" && ! -e "${TEST_NFS_STATE}.neat" && ! -e "${TEST_NFS_STATE}.unmanaged" ]]
      ;;
  esac
done
TEST_PROBE=0 TEST_MOUNT_FAIL=1
rc=0
(source "$tmpdir/pairing.sh"; exit $?) > "$tmpdir/pairing.log" 2>&1 || rc=$?
[[ $rc != 0 ]]
[[ ! -e "${TEST_NFS_STATE}.sudo" && ! -e "${TEST_NFS_STATE}.neat" && ! -e "${TEST_NFS_STATE}.unmanaged" ]]
[[ ! -e "$TEST_GIT_CALLS" ]] || { echo 'Managed pairing changed Git trust configuration' >&2; exit 1; }

# Reuse returns before any helper status/mount operation. Inspection errors also
# stop here; they cannot become permission to invoke an unmanaged fallback.
rm -f "$TEST_NFS_CALLS"
TEST_REUSE_RESULT=0 TEST_MOUNT_FAIL=1
mount_kerrigan_sdk_workspace sima example 22 10.77.0.1 /opt/sima/workspace 4
[[ ! -s "$TEST_NFS_CALLS" ]]
TEST_REUSE_RESULT=73
rc=0
mount_kerrigan_sdk_workspace sima example 22 10.77.0.1 /opt/sima/workspace 4 || rc=$?
[[ "$rc" == 73 && ! -s "$TEST_NFS_CALLS" ]]
TEST_REUSE_RESULT=10
echo 'Kerrigan managed, control-plane and unmanaged pairing tests passed'
