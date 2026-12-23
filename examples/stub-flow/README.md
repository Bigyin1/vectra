# Vectra stub-flow

This Python package demonstrates an RTL, DFT, and backend flow for a CPU and
SoC using a local Conan server and EDA tool stubs. It combines the
[RTL, physical, DFT and cell library extensions](../../docs/api/extensions.md).
The [example synthesis tool](../stub-tools/src/vectra_stub_tools/synthesis.py)
also works [without this flow](../../docs/api/extensions.md#use-synthesis-without-a-flow).
Run `uv sync --frozen` at the repository root to install the example CLI.

[Package diagrams](../../docs/stub-flow.md) · [Commands and publication order](../../docs/advanced/stub-run.md)

Run the end-to-end test from the Vectra repository root.

```sh
uv run --frozen pytest tests/test_stub_flow.py
```
