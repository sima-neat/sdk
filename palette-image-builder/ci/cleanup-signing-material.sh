#!/bin/bash
# Only a workspace claimed by the supplied smoke-run owner is disposable.
set -euo pipefail
[[ $# -ge 3 && "$1" == --owner ]] || { echo "usage: $0 --owner OWNER OUTPUT..." >&2; exit 2; }
owner=$2
[[ "$owner" =~ ^[A-Za-z0-9._-]+$ ]] || exit 2
shift 2
for output in "$@"; do
    [[ -n "$output" && "$output" != / ]] || exit 2
    marker="$output/.pib-smoke-owner"
    [[ -f "$marker" && ! -L "$marker" ]] || continue
    [[ "$(< "$marker")" == "$owner" ]] || continue
    rm -f -- "$output/workspace/keys/"*.key \
        "$output/workspace/keys/"*.secret.asc \
        "$output/workspace/keys/swu-signing.crt" "$output/secure/"*.key
    rm -rf -- "$output/workspace/build/dev-keys"
done
