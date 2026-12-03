# Vectra

Vectra connects hardware stages across Git repositories using Nix. Each stage
has a flake that locks its inputs, builds a result for the primary component
release, and exposes the files as individual Nix outputs. A repository can
contain a single stage or several stage flakes in subdirectories.

The primary RTL release selects shared dependencies such as soft IP, SRAM
configurations, and a technology library. A downstream stage selects its
upstream artifacts and declares any private inputs. Stages can use
`modules.yml` to assemble ordered HDL source lists. Python scripts implement
stage tool calls and RTL source-list generation.

- [Distributed hardware flow and example](docs/nix-flow.md)
- [The modules.yml format](docs/modules-yml.md)

## Verify the example

With Nix and Git installed and flakes enabled, run these checks.

```sh
nix flake check
bash tests/nix/distributed.sh
```
