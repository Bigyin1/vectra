#!/usr/bin/env bash
# Fetch the upstream RTL sources used by the corpus tests.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
corpus="${1:-"$root/rtl-corpus"}"

fetch() {
    local name="$1" revision="$2"
    local checkout="$corpus/$name"
    local url="${3:-https://github.com/pulp-platform/$name.git}"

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

fetch_benchmarks() (
    local version="0.2.0"
    local checksum="0ba4f7711e2e841387537f3a7a4f96f95259fc0edfa87cf464182dd8357025b1"
    local destination="$corpus/eda-benchmarks"
    local release="pulp-benchmarks-v$version"
    local url="https://github.com/pulp-platform/eda-benchmarks/releases/download/v$version"

    if [[ -e "$destination" ]]; then
        if [[ -f "$destination/VERSION" && "$(cat "$destination/VERSION")" == "$version" &&
              -f "$destination/cva6/variants/default/filelist.f" ]]; then
            return
        fi
        echo "Expected PULP EDA Benchmarks $version at $destination" >&2
        return 1
    fi

    local download
    download="$(mktemp -d "$corpus/.eda-benchmarks.XXXXXXXX")"
    trap 'rm -r -- "$download"' EXIT
    curl -fsSL --retry 3 "$url/$release.tar.gz" -o "$download/$release.tar.gz"
    printf '%s  %s\n' "$checksum" "$download/$release.tar.gz" | shasum -a 256 -c -
    tar -xzf "$download/$release.tar.gz" -C "$download"
    mv "$download/$release" "$destination"
)

fetch axi 78831b6feba265d5ee2683bbf42b4150f8a35c43 # v0.39.8
fetch common_cells 9afda9abb565971649c2aa0985639c096f351171 # v1.38.0
fetch veer-eh1 d04b1c7ae675a63dc4307cacfd10547ec937b928 \
    https://github.com/chipsalliance/Cores-VeeR-EH1.git
fetch_benchmarks
