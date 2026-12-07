#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="${NEAT_SDK_TEST_WORK_DIR:-/tmp/neat-sdk-smoke-work}"
HELLO_SRC="${ROOT_DIR}/hello-neat"
HELLO_WORK="${WORK_DIR}/hello-neat"
REPRESENTATIVE_SRC="${ROOT_DIR}/representative-builds"
REPRESENTATIVE_WORK="${WORK_DIR}/representative-builds"
STATUS_JSON="${WORK_DIR}/neat-status.json"
INSIGHT_WAIT_SECONDS="${NEAT_SDK_INSIGHT_WAIT_SECONDS:-30}"
SDK_DEPS_MANIFEST="${SDK_DEPS_MANIFEST:-/usr/local/share/sima-sdk/deps/manifest.json}"
SDK_RELEASE_FILE="${SDK_RELEASE_FILE:-/etc/sdk-release}"

setup_sdk_environment() {
  if [[ -f /opt/bin/simaai-init-build-env ]]; then
    # shellcheck source=/dev/null
    source /opt/bin/simaai-init-build-env modalix >/dev/null 2>&1 || true
  fi

  if [[ -f /etc/profile.d/pkg-config-sysroot.sh ]]; then
    # shellcheck source=/dev/null
    source /etc/profile.d/pkg-config-sysroot.sh
  fi

  export SYSROOT="${SYSROOT:-/opt/toolchain/aarch64/modalix}"
}

run_test() {
  local name="$1"
  shift

  printf '\n========== %s ==========\n' "${name}"
  "$@"
}

test_neat_status() {
  local deadline
  local insight_state

  echo "::group::Neat status"
  deadline=$((SECONDS + INSIGHT_WAIT_SECONDS))
  while true; do
    neat --json | tee "${STATUS_JSON}"
    insight_state="$(
      python3 - "${STATUS_JSON}" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as f:
    data = json.load(f)
print((data.get("components", {}).get("insight", {}) or {}).get("serviceState", ""))
PY
    )"

    if [[ "${insight_state}" == "Running" ]] || (( SECONDS >= deadline )); then
      break
    fi
    sleep 2
  done

  if [[ "${insight_state}" != "Running" ]] && command -v insight-admin >/dev/null 2>&1; then
    echo "Insight did not report Running within ${INSIGHT_WAIT_SECONDS}s; collecting supervisor diagnostics."
    insight-admin status || true
    insight-admin logs 120 || true
  fi

  if [[ "${insight_state}" != "Running" ]]; then
    echo "Unexpected Insight service state after ${INSIGHT_WAIT_SECONDS}s: ${insight_state:-unknown}" >&2
    return 1
  fi

  python3 "${ROOT_DIR}/neat-status/validate_neat_status.py" "${STATUS_JSON}" "${SDK_DEPS_MANIFEST}"
  echo "::endgroup::"
}

test_modalix_cross_toolchain() {
  local smoke_src="${WORK_DIR}/modalix-cross-smoke.cpp"
  local smoke_bin="${WORK_DIR}/modalix-cross-smoke"
  local compiler="${CXX:-aarch64-linux-gnu-g++}"
  local sysroot_libdir="${SYSROOT}/usr/lib/aarch64-linux-gnu"
  local compiler_major
  compiler_major="$("${compiler}" -dumpversion)"
  if [[ "$(sdk_release_value "Platform Channel")" == daily ]]; then
    test "${compiler_major}" -ge 14
  fi
  local sysroot_gcc_libdir="${SYSROOT}/usr/lib/gcc/aarch64-linux-gnu/${compiler_major}"

  test "${SYSROOT}" = "$(readlink -f /opt/toolchain/aarch64/modalix)"
  command -v "${compiler}"
  test -d "${SYSROOT}/usr/include"
  test -d "${sysroot_libdir}"
  test -e "${sysroot_libdir}/libMLArt.so"
  test -e "${sysroot_libdir}/libstdc++.so.6"

  cat > "${smoke_src}" <<'EOF'
#include <iostream>

int main() {
  std::cout << "modalix cross toolchain ok\n";
  return 0;
}
EOF

  "${compiler}" \
    --sysroot="${SYSROOT}" \
    -L"${sysroot_gcc_libdir}" \
    -L"${sysroot_libdir}" \
    -Wl,-rpath-link,"${sysroot_gcc_libdir}" \
    -Wl,-rpath-link,"${sysroot_libdir}" \
    -Wl,-rpath-link,"${SYSROOT}/lib/aarch64-linux-gnu" \
    -o "${smoke_bin}" \
    "${smoke_src}" \
    -Wl,--no-as-needed \
    -lMLArt \
    -Wl,--as-needed
  file "${smoke_bin}"
  file "${smoke_bin}" | grep -Eq 'aarch64|ARM aarch64|ARM64'
}

test_initialized_compiler_flags() {
  local source="${WORK_DIR}/initialized-flags.c"
  printf 'int square(int x) { return x * x; }\n' > "${source}"
  # Exercise the exported flags used by interactive SDK builds. Explicit flag
  # expansion matches make's handling of these SDK-generated argument lists.
  # shellcheck disable=SC2086
  "${CC:-aarch64-linux-gnu-gcc}" ${CPPFLAGS:-} ${CFLAGS:-} \
    -Werror -c "${source}" -o "${WORK_DIR}/initialized-c.o"
  # shellcheck disable=SC2086
  "${CXX:-aarch64-linux-gnu-g++}" ${CPPFLAGS:-} ${CXXFLAGS:-} \
    -Werror -x c++ -c "${source}" -o "${WORK_DIR}/initialized-cxx.o"
}

test_sysroot_overlay_representative() {
  local overlay_script="/usr/local/bin/install-sysroot-overlay.sh"
  local overlay_sysroot="${WORK_DIR}/overlay-sysroot"

  test -x "${overlay_script}"
  rm -rf "${overlay_sysroot}"

  echo "::group::Representative sysroot overlay install"
  "${overlay_script}" "${overlay_sysroot}" \
    libfmt9:arm64 \
    libspdlog1.10:arm64 \
    libcpp-httplib0.11:arm64 \
    libpgm-dev:arm64
  echo "::endgroup::"

  test -e "${overlay_sysroot}/usr/lib/aarch64-linux-gnu/libfmt.so.9.1.0"
  test -e "${overlay_sysroot}/usr/lib/aarch64-linux-gnu/libspdlog.so.1.10.0"
  test -e "${overlay_sysroot}/usr/lib/aarch64-linux-gnu/libcpp-httplib.so.0.11"
  test -e "${overlay_sysroot}/usr/include/asm-generic/errno.h"
}

test_trixie_development_sysroot() {
  local source="${WORK_DIR}/daily-development.cpp"
  local binary="${WORK_DIR}/daily-development"
  local flags
  test -e "${SYSROOT}/usr/include/python3.13/Python.h"
  test -e "${SYSROOT}/usr/include/httplib.h"
  test -e "${SYSROOT}/usr/include/simaai/argminmax.h"
  test -e "${SYSROOT}/usr/include/asm-generic/errno.h"
  cat > "${source}" <<'EOF'
#include <gst/gst.h>
#include <simaai/simaailog.h>
#include <opencv2/core.hpp>
#include <lttng/tracepoint.h>
#include <json/json.h>
#include <zmq.hpp>
#include <fmt/format.h>
#include <spdlog/spdlog.h>
int main(int argc, char **argv) {
  gst_init(&argc, &argv);
  Json::Value value(13);
  spdlog::info("{}", fmt::format("Debian {} sysroot, OpenCV {}", value.asInt(), cv::getVersionMajor()));
  return 0;
}
EOF
  # Exercise the public path with the same rooted lookup used by consumers.
  test ! -L /opt/toolchain/aarch64/modalix
  cat > "${WORK_DIR}/find-glib.cmake" <<'EOF'
set(CMAKE_SYSROOT "/opt/toolchain/aarch64/modalix")
set(CMAKE_FIND_ROOT_PATH "${CMAKE_SYSROOT}")
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
find_package(PkgConfig REQUIRED)
pkg_check_modules(GLIB REQUIRED glib-2.0)
find_library(GLIB_LIBRARY NAMES glib-2.0 HINTS ${GLIB_LIBRARY_DIRS} REQUIRED)
EOF
  cmake -P "${WORK_DIR}/find-glib.cmake"
  flags="$(pkg-config --cflags --libs gstreamer-1.0 fmt spdlog opencv4 lttng-ust jsoncpp)"
  # pkg-config emits a shell-separated compiler argument list.
  # shellcheck disable=SC2086
  "${CXX:-aarch64-linux-gnu-g++}" --sysroot="${SYSROOT}" \
    "${source}" $flags -Wl,--no-as-needed -lMLArt -Wl,--as-needed -o "${binary}"
  file "${binary}" | grep -Eq 'aarch64|ARM aarch64|ARM64'
}

test_internals_representative() {
  local work="${REPRESENTATIVE_WORK}/internals"

  cd "${work}"

  echo "::group::Representative internals configure"
  cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
  echo "::endgroup::"

  echo "::group::Representative internals build"
  cmake --build build -j"$(nproc)"
  echo "::endgroup::"

  test -x build/representative_internals
  file build/representative_internals
  file build/representative_internals | grep -Eq 'aarch64|ARM aarch64|ARM64'
}

test_core_api_representative() {
  local work="${REPRESENTATIVE_WORK}/core-api"

  cd "${work}"

  echo "::group::Representative core API configure"
  cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
  echo "::endgroup::"

  echo "::group::Representative core API build"
  cmake --build build -j"$(nproc)"
  echo "::endgroup::"

  test -x build/representative_core_api
  file build/representative_core_api
  file build/representative_core_api | grep -Eq 'aarch64|ARM aarch64|ARM64'
}

target_python_minor() {
  local include_dir
  include_dir="$(find "${SYSROOT}/usr/include" -maxdepth 1 -type d -name 'python3.*' | sort | head -n 1)"
  if [[ -z "${include_dir}" ]]; then
    echo "No target Python include directory found in ${SYSROOT}/usr/include." >&2
    return 1
  fi
  basename "${include_dir}" | sed 's/^python//'
}

host_python() {
  local candidate

  for candidate in python3 python; do
    if command -v "${candidate}" >/dev/null 2>&1 && "${candidate}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)'; then
      command -v "${candidate}"
      return 0
    fi
  done

  echo "No host-runnable Python 3.8+ found for representative Python extension build." >&2
  return 1
}

test_llima_python_extension_representative() {
  local work="${REPRESENTATIVE_WORK}/llima-python-extension"
  local target_minor
  local host_python
  local python_include
  local python_library

  target_minor="$(target_python_minor)"
  host_python="$(host_python)"
  python_include="${SYSROOT}/usr/include/python${target_minor}"
  python_library="${SYSROOT}/usr/lib/aarch64-linux-gnu/libpython${target_minor}.so"

  test -x "${host_python}"
  test -f "${python_include}/Python.h"
  test -e "${python_library}"

  cd "${work}"

  echo "::group::Representative llima Python extension configure"
  cmake -S . -B build \
    -DCMAKE_BUILD_TYPE=Release \
    -DPYTHON_TARGET_VERSION="${target_minor}" \
    -DPython_EXECUTABLE="${host_python}" \
    -DPython_INCLUDE_DIR="${python_include}" \
    -DPython_LIBRARY="${python_library}"
  echo "::endgroup::"

  echo "::group::Representative llima Python extension build"
  cmake --build build -j"$(nproc)"
  echo "::endgroup::"

  test -e build/representative_llima_python.so
  file build/representative_llima_python.so
  file build/representative_llima_python.so | grep -Eq 'aarch64|ARM aarch64|ARM64'
}

test_hello_neat_cpp() {
  cd "${HELLO_WORK}"

  echo "::group::Hello Neat C++ configure"
  cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
  echo "::endgroup::"

  echo "::group::Hello Neat C++ build"
  cmake --build build -j"$(nproc)"
  echo "::endgroup::"

  test -x build/sima_neat_hello
  file build/sima_neat_hello

  if [[ "${NEAT_SDK_SMOKE_RUN_BINARY:-0}" == "1" ]]; then
    ./build/sima_neat_hello
  else
    echo "Skipping C++ binary execution; CI smoke test validates SDK build setup without a paired DevKit."
  fi
}

test_hello_neat_python() {
  echo "Skipping Python runtime example; pyneat is validated on the DevKit side."
}

test_setup_extensions() {
  local backend_user user_home extensions_dir
  backend_user="${CODE_SERVER_USER:-${OPENVSCODE_SERVER_USER:-}}"
  if [[ -z "${backend_user}" || "${backend_user}" == root ]]; then
    echo "SDK setup must configure a non-root code-server user for extension validation." >&2
    return 1
  fi
  user_home="$(getent passwd "${backend_user}" | cut -d: -f6)"
  test -n "${user_home}"
  extensions_dir="${CODE_SERVER_EXTENSIONS_DIR:-${OPENVSCODE_SERVER_EXTENSIONS_DIR:-${user_home}/.local/share/code-server/extensions}}"
  runuser -u "${backend_user}" -- env HOME="${user_home}" \
    python3 "${ROOT_DIR}/check-setup-extensions.py" "${extensions_dir}"
}

test_code_server() {
  local actual_version auth_secret backend_user http_status https_status
  local cookie_jar="${WORK_DIR}/code-server.cookies"

  if [[ ! -x /opt/code-server/bin/code-server ]]; then
    echo "code-server executable is missing from /opt/code-server/bin/code-server." >&2
    return 1
  fi
  if [[ -e /opt/openvscode-server/bin/openvscode-server ]]; then
    echo "Legacy OpenVSCode Server is still present in the SDK image." >&2
    return 1
  fi
  local CODE_SERVER_VERSION
  CODE_SERVER_VERSION="$(python3 -c 'import json; print(json.load(open("/usr/local/share/sima-sdk/deps/manifest.json"))["code-server"]["version"])')"
  actual_version="$(/opt/code-server/bin/code-server --config /dev/null --version | head -n 1)"
  if [[ "${actual_version%% *}" != "${CODE_SERVER_VERSION}" ]]; then
    echo "Unexpected code-server version: expected ${CODE_SERVER_VERSION}, got ${actual_version}." >&2
    return 1
  fi

  for _ in $(seq 1 30); do
    if supervisorctl status code-server | grep -Fq RUNNING; then
      break
    fi
    sleep 1
  done
  if ! supervisorctl status code-server | grep -F RUNNING; then
    echo "code-server did not reach the supervisor RUNNING state." >&2
    tail -n 100 /var/log/supervisor/code-server.log 2>/dev/null || true
    tail -n 100 /var/log/supervisor/code-server.err.log 2>/dev/null || true
    return 1
  fi
  for _ in $(seq 1 30); do
    if curl -fsS http://127.0.0.1:9999/healthz | grep -Fq '"status":'; then
      break
    fi
    sleep 1
  done
  curl -fsS http://127.0.0.1:9999/healthz | grep -F '"status":'

  backend_user="${CODE_SERVER_USER:-${OPENVSCODE_SERVER_USER:-}}"
  if [[ -n "${backend_user}" ]]; then
    if ! pgrep -u "${backend_user}" -f '/opt/code-server' >/dev/null; then
      echo "No code-server process is running as ${backend_user}." >&2
      # Include the owning user in diagnostics; pgrep alone cannot show it.
      # shellcheck disable=SC2009
      ps -eo user=,pid=,args= | grep -F '/opt/code-server' >&2 || true
      return 1
    fi
  fi

  http_status="$(curl -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:9999/)"
  test "${http_status}" = "302"

  python3 "${ROOT_DIR}/check-code-server-login.py"

  auth_secret="${CODE_SERVER_PASSWORD:-${OPENVSCODE_SERVER_TOKEN:-}}"
  test -n "${auth_secret}"
  http_status="$(curl -sS -o /dev/null -c "${cookie_jar}" -w '%{http_code}' \
    --data-urlencode "password=${auth_secret}" http://127.0.0.1:9999/login)"
  test "${http_status}" = "302"
  curl -fsS -b "${cookie_jar}" 'http://127.0.0.1:9999/?folder=/workspace' >/dev/null

  if [[ -f /sdk-cert/neat-sdk.pem && -f /sdk-cert/neat-sdk-key.pem ]]; then
    https_status="$(curl -ksS -o /dev/null -w '%{http_code}' https://127.0.0.1:10000/healthz)"
    test "${https_status}" = "200"
    curl -kfsS https://127.0.0.1:10000/healthz | grep -F '"status":'
  fi
}

sdk_release_value() {
  local key="$1"
  awk -F= -v key="${key}" '
    $1 ~ "^[[:space:]]*" key "[[:space:]]*$" {
      value = $2
      sub(/^[[:space:]]+/, "", value)
      sub(/[[:space:]]+$/, "", value)
      print value
      exit
    }
  ' "${SDK_RELEASE_FILE}"
}

test_platform_cross_profile() {
  local profile core_status platform_version platform_channel

  test -r "${SDK_RELEASE_FILE}"
  profile="$(sdk_release_value "SDK Profile")"
  core_status="$(sdk_release_value "Neat Core")"
  platform_version="$(sdk_release_value "Platform Version")"
  platform_channel="$(sdk_release_value "Platform Channel")"

  test "${profile}" = "platform-cross"
  test "${core_status}" = "not bundled"
  case "${platform_channel}" in
    release)
      [[ "${platform_version}" =~ ^[0-9]+[.][0-9]+[.][0-9]+$ ]]
      ;;
    daily)
      [[ "${platform_version}" =~ ^[0-9]+[.][0-9]+[.][0-9]+~git[0-9]{12}[.][0-9a-f]+-[0-9]+$ ]]
      ;;
    pre-release)
      [[ "${platform_version}" =~ ^[0-9]+[.][0-9]+[.][0-9]+~pre[0-9]+$ ]]
      ;;
    *)
      return 1
      ;;
  esac
  test ! -e /neat-resources/core-extra
  test ! -e /neat-resources/core-src
  test ! -e /neat-resources/apps-src
}

daily_update_revisions() {
  local platform_base="$1" original="$2"
  awk -v prefix="${platform_base}~git" -v original="${original}" '
    $3 != original && index($3, prefix) == 1 && !seen[$3]++ {
      print $3
      if (++count == 2) exit
    }
  '
}

test_daily_update_cycle() {
  local active="/opt/toolchain/aarch64/modalix" original revision before platform_base
  original="$(sdk_release_value 'Platform Version')"
  platform_base="$(sdk_release_value 'Platform Base')"
  local -a revisions
  sudo apt-get update
  mapfile -t revisions < <(apt-cache madison simaai-palette-modalix |
    daily_update_revisions "${platform_base}" "${original}")
  if [[ ${#revisions[@]} != 2 ]]; then
    echo "Daily update smoke test requires two alternate ${platform_base} revisions; found ${#revisions[@]}." >&2
    return 1
  fi
  before="$(sha256sum "${SDK_RELEASE_FILE}")"
  for revision in "${revisions[@]}" "${original}"; do
    sudo env SDK_PKG_LIST="${SDK_PKG_LIST:-}" sysroot update --sysroot "${active}" "${revision}" --dry-run
    sudo env SDK_PKG_LIST="${SDK_PKG_LIST:-}" sysroot update --sysroot "${active}" "${revision}"
    setup_sdk_environment
    test_modalix_cross_toolchain
    test_trixie_development_sysroot
    (cd "/tmp/modalix-overlay-${revision}" && sha256sum -c "${SYSROOT}/var/lib/sima-sdk/packages.sha256" >/dev/null)
    grep -Fxq "Platform Revision = ${revision}" "${SYSROOT}/var/lib/sima-sdk/sysroot-overlay"
  done
  [[ "$(sha256sum "${SDK_RELEASE_FILE}")" == "${before}" ]]
}

setup_sdk_environment

rm -rf "${WORK_DIR}"
mkdir -p "${HELLO_WORK}" "${REPRESENTATIVE_WORK}" "$(dirname "${STATUS_JSON}")"
cp -a "${HELLO_SRC}/." "${HELLO_WORK}/"
cp -a "${REPRESENTATIVE_SRC}/." "${REPRESENTATIVE_WORK}/"

run_test "Initialized SDK compiler flags" test_initialized_compiler_flags
run_test "code-server browser IDE" test_code_server
run_test "SDK setup installed the required VS Code extensions" test_setup_extensions

if [[ -r "${SDK_RELEASE_FILE}" ]] && [[ "$(sdk_release_value "SDK Profile")" == "platform-cross" ]]; then
  run_test "Core-less SDK profile" test_platform_cross_profile
  run_test "Modalix cross toolchain" test_modalix_cross_toolchain
  if [[ "$(sdk_release_value "Platform Base")" == 3.* || "$(sdk_release_value "Platform Channel")" == daily ]]; then
    run_test "Debian 13 development sysroot" test_trixie_development_sysroot
    if [[ "$(sdk_release_value "Platform Channel")" == daily ]]; then
      run_test "Daily sysroot update cycle" test_daily_update_cycle
    fi
  else
    run_test "Representative sysroot overlay install" test_sysroot_overlay_representative
  fi
  printf '\nCore-less SDK smoke tests passed.\n'
  exit 0
fi

run_test "SDK status: neat --json" test_neat_status
run_test "Modalix cross toolchain" test_modalix_cross_toolchain
if [[ "$(sdk_release_value "Platform Base")" == 3.* || "$(sdk_release_value "Platform Channel")" == daily ]]; then
  run_test "Debian 13 development sysroot" test_trixie_development_sysroot
else
  run_test "Representative sysroot overlay install" test_sysroot_overlay_representative
fi
run_test "Representative internals build" test_internals_representative
run_test "Representative core API build" test_core_api_representative
run_test "Representative llima Python extension build" test_llima_python_extension_representative
run_test "Hello Neat C++ build" test_hello_neat_cpp
run_test "Hello Neat Python runtime" test_hello_neat_python

printf '\nSDK smoke tests passed.\n'
