#!/bin/bash
# CI smoke workspaces contain only disposable signing identities.
set -euo pipefail
for output in "$@"; do
    [[ -n "$output" && "$output" != / ]] || exit 2
    rm -f -- "$output/workspace/keys/"*.key \
        "$output/workspace/keys/"*.secret.asc \
        "$output/workspace/keys/swu-signing.crt" "$output/secure/"*.key
    rm -rf -- "$output/workspace/build/dev-keys"
done
