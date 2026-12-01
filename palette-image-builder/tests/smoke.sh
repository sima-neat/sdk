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
cleanup() { bash "$root/ci/cleanup-signing-material.sh" --owner "$owner" "$output"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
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
    docker run --rm --entrypoint python3 -v "$PWD:/workspace" "$PIB_IMAGE" /workspace/prepare.py
else
    "$pib" shell -c 'dpkg-deb --root-owner-group --build package-root custom-debs/pib-example-app_1.0.0_all.deb'
fi
"$pib" sign-debs
"$pib" verify-debs
"$pib" build --sign --supplier 'PIB CI Test Only'
"$pib" verify
inspector=inspect-payload.py
[[ "$example" != neat-minimal ]] || inspector=inspect-neat-payload.py
# Inspect the signed payload without mounting it or using devices.
docker run --rm --network none --entrypoint python3 \
    -v "$PWD:/workspace:ro" -v "$root/tests:/tests:ro" \
    -v "$root/examples/$example:/example:ro" \
    "$PIB_IMAGE" "/tests/$inspector"
printf 'PIB custom-image qualification passed; artifacts: %s/out\n' "$PWD"
