#!/usr/bin/env bash
# Fetch the upstream RTL sources used by the corpus tests.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
corpus="${1:-"$root/rtl-corpus"}"

fetch() {
    local name="$1" revision="$2"
    local checkout="$corpus/$name"
    local url="https://github.com/pulp-platform/$name.git"

    if [[ ! -e "$checkout" ]]; then
        git init -q "$checkout"
    elif [[ ! -d "$checkout/.git" || -n "$(git -C "$checkout" status --porcelain)" ]]; then
        echo "Expected a clean corpus checkout at $checkout" >&2
        return 1
    fi

    if ! git -C "$checkout" cat-file -e "$revision^{commit}" 2>/dev/null; then
        git -C "$checkout" fetch --no-tags --depth=1 "$url" "$revision"
    fi
    git -C "$checkout" checkout --detach "$revision"
}

fetch axi 78831b6feba265d5ee2683bbf42b4150f8a35c43 # v0.39.8
fetch common_cells 9afda9abb565971649c2aa0985639c096f351171 # v1.38.0
