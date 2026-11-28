#!/usr/bin/env bash
# Publish and consume a netlist with independent checkouts and Nix stores.
set -euo pipefail

root=$(mktemp -d "${TMPDIR:-/tmp}/coreref-cache-test.XXXXXXXX")
root=$(cd "$root" && pwd -P)
cleanup() {
    find "$root" -type d -exec chmod u+w {} +
    rm -rf "$root"
}
trap cleanup EXIT

publish_url=${COREREF_TEST_GITLAB_WRITE_URL:-}
read_url=${COREREF_TEST_GITLAB_READ_URL:-}
if [[ -z "$publish_url" && -z "$read_url" ]]; then
    git init --bare --quiet "$root/remote.git"
    publish_url="$root/remote.git"
    read_url="$publish_url"
elif [[ -z "$publish_url" || -z "$read_url" ]]; then
    printf '%s\n' 'Set both COREREF_TEST_GITLAB_WRITE_URL and COREREF_TEST_GITLAB_READ_URL.' >&2
    exit 2
fi

branch="${root##*/}"
git push --quiet "$publish_url" "HEAD:refs/heads/$branch"
git clone --quiet --branch "$branch" --single-branch "$publish_url" "$root/publisher"
git clone --quiet --branch "$branch" --single-branch "$read_url" "$root/consumer"
test "$(git -C "$root/publisher" rev-parse HEAD)" = "$(git -C "$root/consumer" rev-parse HEAD)"

cache="file://$root/cache"
nix key generate-secret --key-name coreref-integration > "$root/cache.sec"
nix key convert-secret-to-public < "$root/cache.sec" > "$root/cache.pub"
output=$(nix build --no-update-lock-file --no-link --print-out-paths "$root/publisher#netlist")
nix copy --to "$cache?secret-key=$root/cache.sec" "$output"

store="$root/consumer-store"
if nix path-info --store "$store" "$output" >/dev/null 2>&1; then
    printf '%s\n' 'The consumer store already contains the published output.' >&2
    exit 1
fi

received=$(nix build --store "$store" --eval-store auto \
    --no-update-lock-file --no-link --print-out-paths \
    --max-jobs 0 --builders '' --option substituters "$cache" \
    --option require-sigs true --option trusted-public-keys "$(cat "$root/cache.pub")" \
    "$root/consumer#netlist")
test "$received" = "$output"
grep -q '^module soc' "$store$received/netlist.v"
printf 'The independent consumer fetched %s from the signed cache.\n' "$received"
