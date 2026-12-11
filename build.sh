#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${SCRIPT_DIR}/scripts/neat-deps.sh"

DOCKERFILE="${DOCKERFILE:-${SCRIPT_DIR}/Dockerfile}"
CONTEXT_DIR="${CONTEXT_DIR:-${SCRIPT_DIR}}"
IMAGE_NAME="${IMAGE_NAME:-sdk}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
MINIMAL_IMAGE="${MINIMAL_IMAGE:-0}"
SDK_PKG_LIST="${SDK_PKG_LIST:-}"
SDK_BASE_IMAGE="${SDK_BASE_IMAGE:-ubuntu:24.04}"
DOCKER_PLATFORM="${DOCKER_PLATFORM:-}"
# Empty means: resolve both from deps/manifest.json (elxr_version and the
# optional official sdk.sysroot-version pin) through the shared resolver.
BASE_SDK_VERSION="${BASE_SDK_VERSION:-}"
SDK_APT_CHANNEL="${SDK_APT_CHANNEL:-}"
SDK_CROSS_TOOLCHAIN_IMAGE="${SDK_CROSS_TOOLCHAIN_IMAGE:-debian:trixie}"
REQUESTED_PRE_RELEASE_BASE="${REQUESTED_PRE_RELEASE_BASE:-}"
NEAT_BRANCH="${NEAT_BRANCH:-main}"
NEAT_VERSION="${NEAT_VERSION:-latest}"
NEAT_CORE_TARGET="${NEAT_CORE_TARGET:-}"
NEAT_INSIGHT_BRANCH="${NEAT_INSIGHT_BRANCH:-}"
NEAT_INSIGHT_VERSION="${NEAT_INSIGHT_VERSION:-}"
NEAT_CORE_SOURCE_REF="${NEAT_CORE_SOURCE_REF:-}"
NEAT_CORE_SOURCE_REASON="${NEAT_CORE_SOURCE_REASON:-}"
SIMA_CLI_REF="${SIMA_CLI_REF:-$(neat_dependency_ref sima-cli)}"
SIMA_CLI_VERSION="${SIMA_CLI_VERSION:-}"
SDK_PLATFORM_ONLY="$(python3 -c 'import json,sys; print("1" if json.load(open(sys.argv[1])).get("platform-only") is True else "0")' "$(neat_deps_manifest_path)")"
BUILDX_OUTPUT="${BUILDX_OUTPUT:-load}"
BUILDX_CACHE_FROM="${BUILDX_CACHE_FROM:-}"
BUILDX_CACHE_TO="${BUILDX_CACHE_TO:-}"
BUILDX_PROVENANCE="${BUILDX_PROVENANCE:-}"
NEAT_CORE_RESOLUTION_ATTEMPT="${NEAT_CORE_RESOLUTION_ATTEMPT:-${GITHUB_RUN_ID:-}}"
if [[ -z "${NEAT_CORE_RESOLUTION_ATTEMPT}" ]]; then
  NEAT_CORE_RESOLUTION_ATTEMPT="local-$(date -u +%Y%m%d%H%M%S)-$$"
elif [[ -n "${GITHUB_RUN_ATTEMPT:-}" ]]; then
  NEAT_CORE_RESOLUTION_ATTEMPT="${NEAT_CORE_RESOLUTION_ATTEMPT}-${GITHUB_RUN_ATTEMPT}"
fi

usage() {
  cat <<EOF
Usage: $(basename "$0") [--minimal] [image_name] [image_tag]

Builds the Docker image for the current host architecture.

Environment overrides:
  DOCKERFILE   Path to the Dockerfile (default: ${DOCKERFILE})
  CONTEXT_DIR  Docker build context (default: ${CONTEXT_DIR})
  IMAGE_NAME   Docker image name (default: ${IMAGE_NAME})
  IMAGE_TAG    Docker image tag (default: ${IMAGE_TAG})
  MINIMAL_IMAGE  If set to 1, skip rustup/setup-sdk/sysroot-overlay and install sima-cli only for /neat-resources baking (default: ${MINIMAL_IMAGE})
  DOCKER_PLATFORM  Docker platform to build, e.g. linux/amd64 or linux/arm64 (default: current host)
  SDK_BASE_IMAGE  Base Docker image for the SDK host/container userspace (default: ${SDK_BASE_IMAGE})
  SDK_CROSS_TOOLCHAIN_IMAGE  Base image used only to source the pinned aarch64 cross compiler (default: ${SDK_CROSS_TOOLCHAIN_IMAGE})
  BASE_SDK_VERSION  Base eLxr/SiMa SDK package version to install (default: resolved from elxr_version in deps/manifest.json)
  SDK_APT_CHANNEL  Platform package channel: release, pre-release, or daily (default: resolved with BASE_SDK_VERSION)
  NEAT_BRANCH  NEAT Framework branch to bake into /neat-resources (default: ${NEAT_BRANCH})
  NEAT_VERSION  NEAT Framework version/tag to bake into /neat-resources (default: ${NEAT_VERSION})
  NEAT_CORE_TARGET  Override the Neat Core Vulcan package target from deps/manifest.json
  NEAT_INSIGHT_BRANCH  Override the Insight branch/release channel from deps/manifest.json
  NEAT_INSIGHT_VERSION  Override the Insight version/tag from deps/manifest.json
  NEAT_CORE_SOURCE_REF  Override the Core source commit resolved from deps/manifest.json
  NEAT_CORE_SOURCE_REASON  Explain why Core source resolution was skipped
  NEAT_APPS_SOURCE_REF  Override the Apps source commit resolved from deps/manifest.json
  SIMA_CLI_REF  Override the sima-cli release or branch ref from deps/manifest.json
  SIMA_CLI_VERSION  Override the sima-cli branch artifact version (default: manifest spec or latest)
  BUILDX_OUTPUT  Buildx output mode: load, push, or cache-only (default: ${BUILDX_OUTPUT})
  BUILDX_CACHE_FROM  Optional space-separated Buildx registry cache import references
  BUILDX_CACHE_TO  Optional Buildx registry cache export reference
  BUILDX_PROVENANCE  Optional Buildx provenance setting, e.g. false
  NEAT_CORE_RESOLUTION_ATTEMPT  Cache key for rechecking optional Core availability
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    --minimal)
      MINIMAL_IMAGE=1
      shift
      ;;
    *)
      break
      ;;
  esac
done

if [[ $# -ge 1 ]]; then
  IMAGE_NAME="$1"
fi

if [[ $# -ge 2 ]]; then
  IMAGE_TAG="$2"
fi

if [[ $# -gt 2 ]]; then
  usage
  exit 1
fi

if [[ ! -f "${DOCKERFILE}" ]]; then
  echo "Dockerfile not found: ${DOCKERFILE}" >&2
  exit 1
fi

if [[ -z "${BASE_SDK_VERSION}" ]]; then
  manifest_platform_config="$(env -u PRE_RELEASE_BASE -u STABLE_BASE_SDK_VERSION \
    SDK_DEPS_MANIFEST="$(neat_deps_manifest_path)" "${SCRIPT_DIR}/scripts/resolve-platform-config.sh")" || {
    echo "Platform selection from deps/manifest.json failed" >&2
    exit 1
  }
  manifest_channel="$(printf '%s\n' "${manifest_platform_config}" | sed -n 's/^sdk_apt_channel=//p')"
  if [[ -n "${SDK_APT_CHANNEL}" && "${SDK_APT_CHANNEL}" != "${manifest_channel}" ]]; then
    echo "SDK_APT_CHANNEL=${SDK_APT_CHANNEL} differs from the manifest's ${manifest_channel} platform; set BASE_SDK_VERSION too to override" >&2
    exit 1
  fi
  SDK_APT_CHANNEL="${manifest_channel}"
  BASE_SDK_VERSION="$(printf '%s\n' "${manifest_platform_config}" | sed -n 's/^base_sdk_version=//p')"
  [[ -n "${SDK_APT_CHANNEL}" && -n "${BASE_SDK_VERSION}" ]] || { echo "Platform version resolution failed" >&2; exit 1; }
elif [[ -z "${SDK_APT_CHANNEL}" ]]; then
  echo "BASE_SDK_VERSION=${BASE_SDK_VERSION} needs SDK_APT_CHANNEL (release, pre-release or daily)" >&2
  exit 1
fi

if [[ "${SDK_APT_CHANNEL}" == daily && "${BASE_SDK_VERSION}" != *~git* ]]; then
  platform_config="$(PRE_RELEASE_BASE="${BASE_SDK_VERSION}" \
    STABLE_BASE_SDK_VERSION="${BASE_SDK_VERSION}" \
    "${SCRIPT_DIR}/scripts/resolve-platform-config.sh")"
  SDK_APT_CHANNEL="$(printf '%s\n' "${platform_config}" | sed -n 's/^sdk_apt_channel=//p')"
  REQUESTED_PRE_RELEASE_BASE="${BASE_SDK_VERSION}"
  BASE_SDK_VERSION="$(printf '%s\n' "${platform_config}" | sed -n 's/^base_sdk_version=//p')"
  [[ -n "${BASE_SDK_VERSION}" ]] || { echo "Platform version resolution failed" >&2; exit 1; }
fi

if [[ "${SDK_PLATFORM_ONLY}" == 1 ]]; then
  NEAT_CORE_SOURCE_REF=""
  NEAT_CORE_SOURCE_REASON="platform-only SDK does not bundle Core"
  NEAT_APPS_SOURCE_REF=""
elif [[ -z "${NEAT_CORE_SOURCE_REF}" ]]; then
  if resolved_core_source_ref="$(
    neat_resolve_dependency_source_ref core https://github.com/sima-neat/core.git
  )"; then
    NEAT_CORE_SOURCE_REF="${resolved_core_source_ref}"
  else
    resolve_status=$?
    if [[ "${resolve_status}" == "3" ]]; then
      core_manifest_ref="$(neat_dependency_ref core)"
      NEAT_CORE_SOURCE_REASON="requested Core source ref ${core_manifest_ref} does not exist yet"
    else
      exit "${resolve_status}"
    fi
  fi
fi
if [[ "${SDK_PLATFORM_ONLY}" != 1 ]]; then
  NEAT_APPS_SOURCE_REF="${NEAT_APPS_SOURCE_REF:-$(
    neat_resolve_dependency_source_ref apps https://github.com/sima-neat/apps.git
  )}"
fi

if [[ "${SIMA_CLI_REF}" == *:* ]]; then
  sima_cli_ref_spec="${SIMA_CLI_REF#*:}"
  SIMA_CLI_REF="${SIMA_CLI_REF%%:*}"
  SIMA_CLI_VERSION="${SIMA_CLI_VERSION:-${sima_cli_ref_spec}}"
else
  SIMA_CLI_VERSION="${SIMA_CLI_VERSION:-latest}"
fi

if [[ "${SIMA_CLI_REF}" =~ ^v[0-9]+[.][0-9]+[.][0-9]+([A-Za-z0-9_.-]+)?$ ]]; then
  if [[ "${SIMA_CLI_VERSION}" != "latest" ]]; then
    echo "A sima-cli PyPI release ref such as ${SIMA_CLI_REF} must not specify an artifact version." >&2
    exit 1
  fi
else
  if [[ ! "${SIMA_CLI_REF}" =~ ^[A-Za-z0-9._/-]+$ ]]; then
    echo "Unsupported sima-cli branch ref: ${SIMA_CLI_REF}" >&2
    exit 1
  fi
  if [[ "${SIMA_CLI_VERSION}" == "latest" ]]; then
    sima_cli_ref_key="$(python3 - "${SIMA_CLI_REF}" <<'PY'
import sys
import urllib.parse

print(urllib.parse.quote(sys.argv[1], safe=""))
PY
)"
    SIMA_CLI_VERSION="$(
      curl --fail --silent --show-error --location --retry 3 \
        "https://artifacts.neat.sima.ai/sima-cli/${sima_cli_ref_key}/latest.tag"
    )"
    SIMA_CLI_VERSION="${SIMA_CLI_VERSION//$'\r'/}"
    SIMA_CLI_VERSION="${SIMA_CLI_VERSION//$'\n'/}"
  fi
  if [[ ! "${SIMA_CLI_VERSION}" =~ ^[A-Fa-f0-9]+$ ]]; then
    echo "Resolved sima-cli artifact version must be a hexadecimal commit identifier: ${SIMA_CLI_VERSION}" >&2
    exit 1
  fi
fi

git_branch="$(git -C "${SCRIPT_DIR}" branch --show-current 2>/dev/null || true)"
git_hash="$(git -C "${SCRIPT_DIR}" rev-parse --short HEAD 2>/dev/null || true)"
git_tag=""
if [[ "${GITHUB_REF_TYPE:-}" == "tag" && -n "${GITHUB_REF_NAME:-}" ]]; then
  git_tag="${GITHUB_REF_NAME}"
elif [[ -z "${GITHUB_REF_TYPE:-}" ]]; then
  git_tag="$(git -C "${SCRIPT_DIR}" describe --tags --exact-match HEAD 2>/dev/null || true)"
fi

if [[ -z "${git_branch}" ]]; then
  if [[ "${GITHUB_REF_TYPE:-}" == "branch" && -n "${GITHUB_REF_NAME:-}" ]]; then
    git_branch="${GITHUB_REF_NAME}"
  else
    git_branch="unknown"
  fi
fi

if [[ -z "${git_hash}" ]]; then
  git_hash="nogit"
fi

git_branch="${git_branch//\//_}"

if [[ -n "${git_tag}" ]]; then
  sdk_release_ref="${git_tag}"
else
  sdk_release_ref="${git_branch}-${git_hash}"
fi

host_arch="$(uname -m)"

if [[ -n "${DOCKER_PLATFORM}" ]]; then
  docker_platform="${DOCKER_PLATFORM}"
else
  case "${host_arch}" in
    x86_64|amd64)
      docker_platform="linux/amd64"
      ;;
    aarch64|arm64)
      docker_platform="linux/arm64"
      ;;
    *)
      echo "Unsupported host architecture: ${host_arch}" >&2
      exit 1
      ;;
  esac
fi

image_ref="${IMAGE_NAME}:${IMAGE_TAG}"

echo "Building ${image_ref}"
echo "Host architecture: ${host_arch}"
echo "Docker platform: ${docker_platform}"
echo "Git branch: ${git_branch}"
echo "Git hash: ${git_hash}"
echo "SDK release ref: ${sdk_release_ref}"
echo "Base SDK version: ${BASE_SDK_VERSION}"
echo "SDK apt channel: ${SDK_APT_CHANNEL}"
echo "Requested pre-release base: ${REQUESTED_PRE_RELEASE_BASE:-<none>}"
echo "SDK base image: ${SDK_BASE_IMAGE}"
echo "SDK cross toolchain image: ${SDK_CROSS_TOOLCHAIN_IMAGE}"
echo "Minimal image mode: ${MINIMAL_IMAGE}"
if [[ "${MINIMAL_IMAGE}" == "1" ]]; then
  echo "Minimal mode note: full setup-sdk is skipped; sima-cli is installed via the official installer for baked /neat-resources."
fi
echo "NEAT branch: ${NEAT_BRANCH}"
echo "NEAT version: ${NEAT_VERSION}"
echo "NEAT Core target override: ${NEAT_CORE_TARGET:-<deps/manifest.json>}"
echo "NEAT Insight branch override: ${NEAT_INSIGHT_BRANCH:-<deps/manifest.json>}"
echo "NEAT Insight version override: ${NEAT_INSIGHT_VERSION:-<deps/manifest.json>}"
echo "NEAT Core source commit: ${NEAT_CORE_SOURCE_REF:-<not available>}"
echo "NEAT Core source result: ${NEAT_CORE_SOURCE_REASON:-resolved}"
echo "NEAT Core resolution attempt: ${NEAT_CORE_RESOLUTION_ATTEMPT}"
echo "NEAT Apps source commit: ${NEAT_APPS_SOURCE_REF}"
echo "sima-cli ref: ${SIMA_CLI_REF}"
echo "sima-cli artifact version: ${SIMA_CLI_VERSION}"

if docker buildx version >/dev/null 2>&1; then
  buildx_cmd=(
    docker buildx build
    --platform "${docker_platform}"
    --build-arg SDK_PKG_LIST="${SDK_PKG_LIST}"
    --build-arg MINIMAL_IMAGE="${MINIMAL_IMAGE}"
    --build-arg SDK_BASE_IMAGE="${SDK_BASE_IMAGE}"
    --build-arg SDK_CROSS_TOOLCHAIN_IMAGE="${SDK_CROSS_TOOLCHAIN_IMAGE}"
    --build-arg BASE_SDK_VERSION="${BASE_SDK_VERSION}"
    --build-arg SDK_APT_CHANNEL="${SDK_APT_CHANNEL}"
    --build-arg SDK_PLATFORM_ONLY="${SDK_PLATFORM_ONLY}"
    --build-arg REQUESTED_PRE_RELEASE_BASE="${REQUESTED_PRE_RELEASE_BASE}"
    --build-arg NEAT_BRANCH="${NEAT_BRANCH}"
    --build-arg NEAT_VERSION="${NEAT_VERSION}"
    --build-arg NEAT_CORE_TARGET="${NEAT_CORE_TARGET}"
    --build-arg NEAT_INSIGHT_BRANCH="${NEAT_INSIGHT_BRANCH}"
    --build-arg NEAT_INSIGHT_VERSION="${NEAT_INSIGHT_VERSION}"
    --build-arg NEAT_CORE_SOURCE_REF="${NEAT_CORE_SOURCE_REF}"
    --build-arg NEAT_CORE_SOURCE_REASON="${NEAT_CORE_SOURCE_REASON}"
    --build-arg NEAT_CORE_RESOLUTION_ATTEMPT="${NEAT_CORE_RESOLUTION_ATTEMPT}"
    --build-arg NEAT_APPS_SOURCE_REF="${NEAT_APPS_SOURCE_REF}"
    --build-arg SIMA_CLI_REF="${SIMA_CLI_REF}"
    --build-arg SIMA_CLI_VERSION="${SIMA_CLI_VERSION}"
    --build-arg SDK_GIT_BRANCH="${git_branch}"
    --build-arg SDK_GIT_HASH="${git_hash}"
    --build-arg SDK_RELEASE_REF="${sdk_release_ref}"
    -f "${DOCKERFILE}"
    -t "${image_ref}"
  )

  case "${BUILDX_OUTPUT}" in
    load)
      buildx_cmd+=(--load)
      ;;
    push)
      buildx_cmd+=(--push)
      ;;
    cache-only)
      ;;
    *)
      echo "Unsupported BUILDX_OUTPUT: ${BUILDX_OUTPUT} (expected load, push, or cache-only)" >&2
      exit 1
      ;;
  esac

  if [[ -n "${BUILDX_CACHE_FROM}" ]]; then
    read -r -a cache_from_refs <<< "${BUILDX_CACHE_FROM}"
    for cache_from_ref in "${cache_from_refs[@]}"; do
      buildx_cmd+=(--cache-from "type=registry,ref=${cache_from_ref}")
    done
  fi
  if [[ -n "${BUILDX_CACHE_TO}" ]]; then
    buildx_cmd+=(--cache-to "type=registry,ref=${BUILDX_CACHE_TO},mode=max,oci-mediatypes=true,image-manifest=true")
  fi
  if [[ -n "${BUILDX_PROVENANCE}" ]]; then
    buildx_cmd+=(--provenance="${BUILDX_PROVENANCE}")
  fi

  buildx_cmd+=("${CONTEXT_DIR}")
  exec "${buildx_cmd[@]}"
fi

if [[ "${BUILDX_OUTPUT}" != "load" || -n "${BUILDX_CACHE_FROM}${BUILDX_CACHE_TO}" ]]; then
  echo "Buildx is required for output mode '${BUILDX_OUTPUT}' and registry cache support." >&2
  exit 1
fi

build_cmd=(
  docker build
  --platform "${docker_platform}"
  --build-arg SDK_PKG_LIST="${SDK_PKG_LIST}"
  --build-arg MINIMAL_IMAGE="${MINIMAL_IMAGE}"
  --build-arg SDK_BASE_IMAGE="${SDK_BASE_IMAGE}"
  --build-arg SDK_CROSS_TOOLCHAIN_IMAGE="${SDK_CROSS_TOOLCHAIN_IMAGE}"
  --build-arg BASE_SDK_VERSION="${BASE_SDK_VERSION}"
  --build-arg SDK_APT_CHANNEL="${SDK_APT_CHANNEL}"
  --build-arg SDK_PLATFORM_ONLY="${SDK_PLATFORM_ONLY}"
  --build-arg REQUESTED_PRE_RELEASE_BASE="${REQUESTED_PRE_RELEASE_BASE}"
  --build-arg NEAT_BRANCH="${NEAT_BRANCH}"
  --build-arg NEAT_VERSION="${NEAT_VERSION}"
  --build-arg NEAT_CORE_TARGET="${NEAT_CORE_TARGET}"
  --build-arg NEAT_INSIGHT_BRANCH="${NEAT_INSIGHT_BRANCH}"
  --build-arg NEAT_INSIGHT_VERSION="${NEAT_INSIGHT_VERSION}"
  --build-arg NEAT_CORE_SOURCE_REF="${NEAT_CORE_SOURCE_REF}"
  --build-arg NEAT_CORE_SOURCE_REASON="${NEAT_CORE_SOURCE_REASON}"
  --build-arg NEAT_CORE_RESOLUTION_ATTEMPT="${NEAT_CORE_RESOLUTION_ATTEMPT}"
  --build-arg NEAT_APPS_SOURCE_REF="${NEAT_APPS_SOURCE_REF}"
  --build-arg SIMA_CLI_REF="${SIMA_CLI_REF}"
  --build-arg SIMA_CLI_VERSION="${SIMA_CLI_VERSION}"
  --build-arg SDK_GIT_BRANCH="${git_branch}"
  --build-arg SDK_GIT_HASH="${git_hash}"
  --build-arg SDK_RELEASE_REF="${sdk_release_ref}"
  -f "${DOCKERFILE}"
  -t "${image_ref}"
)
build_cmd+=("${CONTEXT_DIR}")
exec "${build_cmd[@]}"
