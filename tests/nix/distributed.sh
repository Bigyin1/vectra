#!/usr/bin/env bash
# Build nested stage flakes from independent, revision-pinned Git repositories.
set -euo pipefail

project=$(cd "$(dirname "$0")/../.." && pwd -P)
examples="$project/examples/nix-flow"
stub="$project/examples/stub-flow/projects"
root=$(mktemp -d "${TMPDIR:-/tmp}/vectra-nix-flow.XXXXXXXX")
root=$(cd "$root" && pwd -P)
trap 'find "$root" -type d -exec chmod u+w {} + && rm -rf "$root"' EXIT

new_repo() {
    local name=$1
    git init --quiet --initial-branch=main "$root/$name"
    git init --quiet --bare --initial-branch=main "$root/$name.git"
    git -C "$root/$name" remote add origin "$root/$name.git"
}

commit() {
    local repo=$1
    git -C "$root/$repo" add --all || return
    git -C "$root/$repo" -c user.name=Fixture -c user.email=fixture@example.invalid \
        -c commit.gpgsign=false commit --quiet -m "$2" >&2
}

ref() {
    local repo=$1 directory=${2:-}
    local revision
    revision=$(git -C "$root/$repo" rev-parse HEAD)
    printf 'git+file://%s/%s.git?ref=main&rev=%s' "$root" "$repo" "$revision"
    if [[ -n "$directory" ]]; then
        printf '&dir=%s' "$directory"
    fi
}

flake() {
    local directory=$1
    shift
    {
        printf '{\n  inputs.flow.url = "%s";\n' "$flow"
        local input
        for input in "$@"; do
            printf '  inputs.%s.url = "%s";\n' "${input%%=*}" "${input#*=}"
        done
        printf '  outputs = inputs: import ./release.nix inputs;\n}\n'
    } > "$directory/flake.nix"
}

lock_release() {
    local repo=$1 directory=${2:-}
    commit "$repo" "Prepare flake ${directory:-root}" || return
    nix flake lock --quiet "$root/$repo/$directory" || return
    commit "$repo" "Lock flake ${directory:-root}" || return
    git -C "$root/$repo" push --quiet origin main || return
    ref "$repo" "$directory"
}

primary() {
    local repo=$1 specification=$2
    shift 2
    cp "$examples/primary.nix" "$root/$repo/release.nix"
    printf '%s\n' "$specification" > "$root/$repo/package.json"
    flake "$root/$repo" "$@"
    lock_release "$repo"
}

stage() {
    local repo=$1 directory=$2 recipe=$3
    shift 3
    local checkout="$root/$repo/$directory"
    mkdir -p "$checkout"
    cp "$examples/stages/$recipe.nix" "$checkout/release.nix"
    cp "$examples/tool.py" "$checkout/tool.py"
    flake "$checkout" "$@"
    lock_release "$repo" "$directory"
}

physical() {
    local repo=$1 kind=$2 model=$3
    shift 3
    new_repo "$repo"
    cp "$stub/$repo/rtl/$model" "$root/$repo/"
    cp "$stub/$repo/$repo."{lib,lef,gds} "$root/$repo/"
    primary "$repo" "{\"name\":\"$repo\",\"version\":\"1.0\",\"kind\":\"$kind\",\"default\":\"rtl\",\"files\":{\"rtl\":\"$model\",\"liberty\":\"$repo.lib\",\"lef\":\"$repo.lef\",\"gds\":\"$repo.gds\"}}" "$@"
}

build() {
    nix build --no-update-lock-file --no-link --print-out-paths "$@"
}

new_repo flow
cp "$project/"flake.{nix,lock} "$root/flow/"
cp -R "$project/nix" "$root/flow/"
commit flow "Nix release library"
git -C "$root/flow" push --quiet origin main
flow=$(ref flow)

new_repo stdlib
cp "$stub/stdlib/rtl/util.sv" "$root/stdlib/"
stdlib=$(primary stdlib '{"name":"stdlib","version":"1.0","kind":"soft-ip","default":"rtl","files":{"rtl":"util.sv"}}')

techlib=$(physical techlib techlib stdcells.sv)
small=$(physical sram-256x32 compiled-memory sram_256x32.sv "techlib=$techlib")
large=$(physical sram-512x64 compiled-memory sram_512x64.sv "techlib=$techlib")

new_repo scripts
cp "$stub/backend-scripts/common.tcl" "$root/scripts/"
scripts=$(primary scripts '{"name":"backend-scripts","version":"1.0","kind":"scripts","default":"tcl","files":{"tcl":"common.tcl"}}')

new_repo rtl
cp "$examples/soc.sv" "$root/rtl/"
rtl=$(primary rtl '{"name":"demo.soc","version":"1.0","kind":"hard-macro","default":"rtl","files":{"rtl":"soc.sv"}}' \
    "stdlib=$stdlib" "techlib=$techlib" "small=$small" "large=$large")

for repo in insertion backend scan vectors; do
    new_repo "$repo"
done
insertion=$(stage insertion "" insert "rtl=$rtl")
synthesis=$(stage backend synth synth "insertion=$insertion" "scripts=$scripts")
scan=$(stage scan "" scan "synthesis=$synthesis")
route=$(stage backend route route "synthesis=$synthesis" "scan=$scan" "scripts=$scripts")
vectors=$(stage vectors "" vectors "route=$route")

netlist=$(build "$synthesis#netlist")
gds=$(build "$route#gds")
lef=$(build "$route#lef")
vectors_out=$(build "$vectors#vectors")
python3 "$project/tests/nix/verify.py" "$netlist" "$gds" "$vectors_out"

# Try an editable stage-specific dependency without changing the published lock.
printf '\n# Local Tcl change.\n' >> "$root/scripts/common.tcl"
local_netlist=$(nix build --no-link --print-out-paths --no-write-lock-file \
    --override-input scripts "git+file://$root/scripts" "$synthesis#netlist")
test "$local_netlist" != "$netlist"
test "$(build "$synthesis#netlist")" = "$netlist"

# Scan Tcl is valid for one synthesis result, even if the primary is unchanged.
commit scripts "Change the stage-specific scripts"
git -C "$root/scripts" push --quiet origin main
updated_scripts=$(ref scripts)
updated_synth=$(stage backend updated synth "insertion=$insertion" "scripts=$updated_scripts")
stale_scan=$(stage backend stale route "synthesis=$updated_synth" "scan=$scan" "scripts=$updated_scripts")
if nix eval --raw "$stale_scan#gds.drvPath" > "$root/stale.log" 2>&1; then
    printf '%s\n' "Unexpected success for stale scan Tcl." >&2
    exit 1
fi
grep -q 'scan Tcl was generated for a different synthesis result' "$root/stale.log"

# Two packages at version 1.0 can still carry different exact primary releases.
printf '\n// A new RTL commit for version 1.0.\n' >> "$root/rtl/soc.sv"
commit rtl "Change the RTL"
git -C "$root/rtl" push --quiet origin main
changed=$(ref rtl)
insertion2=$(stage insertion changed insert "rtl=$changed")
synthesis2=$(stage backend changed synth "insertion=$insertion2" "scripts=$scripts")
mixed=$(stage backend mixed route "synthesis=$synthesis2" "scan=$scan" "scripts=$scripts")
if nix eval --raw "$mixed#gds.drvPath" > "$root/mixed.log" 2>&1; then
    printf '%s\n' "Unexpected success for different primary releases." >&2
    exit 1
fi
grep -q 'upstream results have different primary releases' "$root/mixed.log"

# A second store can retrieve a selected output with builders disabled.
cache="file://$root/cache"
nix key generate-secret --key-name vectra-test > "$root/cache.sec"
nix key convert-secret-to-public < "$root/cache.sec" > "$root/cache.pub"
nix copy --to "$cache?secret-key=$root/cache.sec" "$lef" "$gds"
consumer="$root/consumer-store"
received=$(nix build --store "$consumer" --eval-store auto \
    --no-update-lock-file --no-link --print-out-paths --max-jobs 0 --builders '' \
    --option substituters "$cache" --option require-sigs true \
    --option trusted-public-keys "$(cat "$root/cache.pub")" "$route#lef")
test "$received" = "$lef"
test -f "$consumer$lef/soc.lef"
test ! -e "$consumer$gds"
printf '%s\n' "Independent Git stages, editable input, lineage checks, and selective cache retrieval passed."
