#!/usr/bin/env bash
# Exercise the public SDK through the fixture Flow CLI.
set -euo pipefail
cd "$1"
baseline=$2
cli=(nix run --no-update-lock-file "$baseline#flow" --)
lock=$(mktemp)
cp flake.lock "$lock"

nix develop --no-update-lock-file "$baseline" --command bash -ec '
    python -c "from coreref import Project; from coreref_flow.cli import app"
    coreref-flow deps
' | grep -F $'status-register\t'

"${cli[@]}" workspace checkout counter/increment .coreref/increment
cp /suite/variants/increment.v .coreref/increment/rtl/increment.v
if conflict=$("${cli[@]}" build rtl . --no-link 2>&1); then
    printf 'An inconsistent increment checkout unexpectedly built.\n' >&2
    exit 1
fi
grep -F 'conflicting revisions of increment' <<<"$conflict"
grep -F 'counter/increment:' <<<"$conflict"
grep -F 'status-register/increment:' <<<"$conflict"
"${cli[@]}" workspace add status-register/increment .coreref/increment
rtl=$("${cli[@]}" build rtl . --no-link)
grep -rF '// Workspace override' "$rtl/hdl"
rtl_url=$("${cli[@]}" build rtl "path:$PWD" --no-link)
grep -rF '// Workspace override' "$rtl_url/hdl"
cmp "$lock" flake.lock
"${cli[@]}" workspace remove counter/increment
"${cli[@]}" workspace remove status-register/increment
locked_rtl=$("${cli[@]}" build rtl "path:$PWD" --no-link)
test "$locked_rtl" != "$rtl_url"
cmp "$lock" flake.lock

# Disable DFT in the test checkout while leaving its script in place.
sed -i 's/enabled = true;/enabled = false;/' flake.nix
if nix eval --no-update-lock-file --raw .#dft.drvPath >/dev/null 2>&1; then
    printf 'DFT is still available after setting dft.enabled to false.\n' >&2
    exit 1
fi
nix eval --no-update-lock-file --raw .#synth.stagePlan |
    grep -F -- '-soc-rtl-synthesis-input/hdl'
netlist=$(nix build --no-update-lock-file --no-link --print-out-paths .#netlist)
grep -F 'module soc' "$netlist/netlist.v"
cmp "$lock" flake.lock
