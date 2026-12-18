#!/bin/bash
# Full custom image qualification on a native builder; never contacts a board.
set -euo pipefail
root="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)"
: "${PIB_IMAGE:?Set PIB_IMAGE to the image under test}"
example=${PIB_EXAMPLE:-custom-image}
case "$example" in custom-image|neat-minimal) ;; *) echo "Unknown PIB_EXAMPLE" >&2; exit 2 ;; esac
owner=${PIB_SMOKE_OWNER:-local-$$}
[[ "$owner" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "Invalid PIB_SMOKE_OWNER" >&2; exit 2; }
output="${PIB_TEST_OUTPUT:-$root/test-output}"
mkdir -p -- "$(dirname -- "$output")"
# Atomically reserve a new directory. Never arm cleanup for existing output,
# even if a previous smoke run left an ownership marker there.
if ! mkdir -- "$output"; then
    echo "PIB_TEST_OUTPUT must name an unused, nonexistent directory: $output" >&2
    exit 2
fi
output="$(CDPATH='' cd -- "$output" && pwd)"
printf '%s\n' "$owner" > "$output/.pib-smoke-owner"
package_volume=
cleanup() {
    bash "$root/ci/cleanup-signing-material.sh" --owner "$owner" "$output"
    if [[ -n "$package_volume" ]]; then
        docker rm -f "$package_volume" >/dev/null 2>&1 || true
        docker volume rm "$package_volume" >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
phase() {
    local name=$1 start=$SECONDS
    shift
    "$@"
    echo "PIB_PHASE $name seconds=$((SECONDS-start))"
}
pib="$root/host/pib"
cd "$output"
"$pib" doctor
"$pib" init workspace --example "$example"
cd workspace
# Prove the installed example spec is the checked-in input, not a generated recipe.
cmp "$root/examples/$example/image.yaml" image.yaml
"$pib" keys init --cn 'PIB CI Test Only'
mkdir -m 700 ../secure
mv keys/ca.key ../secure/
if [[ "$example" == neat-minimal ]]; then
    candidate="pib-package-neat-${owner}-$$"
    if docker volume inspect "$candidate" >/dev/null 2>&1; then
        echo "Refusing an existing test volume: $candidate" >&2
        exit 1
    fi
    docker volume create "$candidate" >/dev/null
    package_volume=$candidate
    prepare_args=(../kernel.git)
    [[ -z "${PIB_KERNEL_SEED:-}" ]] || prepare_args+=(--source "$PIB_KERNEL_SEED")
    phase kernel-source python3 prepare-kernel.py "${prepare_args[@]}"
    unset PIB_KERNEL_URL PIB_KERNEL_REF
    export PIB_KERNEL_SRC="$output/kernel.git" PIB_PACKAGE_VOLUME="$package_volume"
    "$pib" keys fit
    if [[ -n "${PIB_S3_CACHE:-}" ]]; then
        mkdir -p "$PIB_S3_CACHE/compiler"
        docker run --rm --entrypoint bash \
            -v "$package_volume:/package" -v "$PIB_S3_CACHE/compiler:/cache" "$PIB_IMAGE" -ceu '
                mkdir -p /package/ccache
                cp -a /cache/. /package/ccache/
                CCACHE_DIR=/package/ccache ccache --zero-stats'
    fi
    phase kernel-package "$pib" package -p linux
    if [[ -n "${PIB_S3_CACHE:-}" ]]; then
        docker run --rm --entrypoint bash \
            -e CACHE_UID="$(id -u)" -e CACHE_GID="$(id -g)" \
            -v "$package_volume:/package" -v "$PIB_S3_CACHE/compiler:/cache" \
            -v "$PIB_S3_CACHE:/evidence" "$PIB_IMAGE" -ceu '
                export CCACHE_DIR=/package/ccache
                ccache --max-size 2G
                ccache --cleanup
                ccache --show-stats
                ccache --print-stats --format=json > /cache-statistics.json
                find /cache -mindepth 1 -delete
                cp -a /package/ccache/. /cache/
                cp /cache-statistics.json /evidence/statistics.json
                chmod -R a+rX /cache
                chmod a+r /evidence/statistics.json
                chown -R "$CACHE_UID:$CACHE_GID" /cache
                chown "$CACHE_UID:$CACHE_GID" /evidence/statistics.json'
        mkdir -p "$PIB_S3_CACHE/source"
        cp -a "$output/kernel.git/." "$PIB_S3_CACHE/source/"
    fi
    phase runtime-packages docker run --rm --entrypoint python3 -v "$PWD:/workspace" "$PIB_IMAGE" /workspace/prepare.py
else
    "$pib" shell -c 'dpkg-deb --root-owner-group --build package-root custom-debs/pib-example-app_1.0.0_all.deb'
fi
"$pib" sign-debs
"$pib" verify-debs
phase image-build "$pib" build --supplier 'PIB CI Test Only'
"$pib" sign
"$pib" verify --ca keys/ca.crt
inspector=inspect-payload.py
[[ "$example" != neat-minimal ]] || inspector=inspect-neat-payload.py
# Inspect the signed payload without mounting it or using devices.
phase payload-validation docker run --rm --network none --entrypoint python3 \
    -v "$PWD:/workspace:ro" -v "$root/tests:/tests:ro" \
    -v "$root/examples/$example:/example:ro" \
    "$PIB_IMAGE" "/tests/$inspector"
if [[ "$example" == neat-minimal ]]; then
    phase kernel-validation docker run --rm --network none --entrypoint python3 \
        -v "$PWD:/workspace:ro" -v "$root/tests:/tests:ro" -v "$output:/evidence" \
        "$PIB_IMAGE" /tests/inspect-neat-kernel.py --output /evidence/kernel-verification.json
fi
printf 'PIB custom-image qualification passed; artifacts: %s/out\n' "$PWD"
