# Follow an SoC through Stub Flow

[Recipes](../examples/stub-flow/projects) · [Run the example](advanced/stub-run.md)

The [flow](../examples/stub-flow/src/vectra_stub_flow) uses Python functions
in place of EDA tools. It publishes real Conan packages. Each row describes
a direct request. The projects choose versions in their own `conanfile.py`.

| Consumer | Inputs |
| --- | --- |
| CPU DFT insertion | CPU RTL |
| CPU synthesis | CPU DFT RTL |
| CPU Scan Tcl | CPU synthesis |
| CPU PnR | CPU synthesis and Scan Tcl |
| CPU DFT simulation | CPU PnR |
| SoC RTL | CPU RTL, standard library, IRQ router, two memories and technology library |
| SoC physical lint | The same RTL graph plus CPU PnR through `dev_requires` |
| SoC synthesis | SoC DFT RTL, CPU PnR, both memories, technology library and backend scripts |
| SoC PnR | SoC synthesis and Scan Tcl, CPU PnR, both memories, technology library and backend scripts |

The [SoC PnR recipe](../examples/stub-flow/projects/soc/backend/pnr/conanfile.py)
takes its own synthesis and Scan Tcl results through `upstream`.
CPU PnR is also a stage result, but the SoC uses it as a library through
`requires` alongside memories, the technology library and scripts.
The lint command lists `upstream` and `dependencies` separately.

## CPU branches

Start with `demo-cpu/1.0`. The example contains multiple versions of some
generated packages. Follow the exact references in the chosen PnR recipe
back to its producers. The default SoC recipes request `demo-cpu-pnr/1.0`.
Publishing another PnR version leaves those declarations unchanged.

The flow checks that a supplied scan script depends on the selected
synthesis package. It uses `ctx.upstream.is_ancestor` to check this
relationship in Conan's graph. The flow also decides which physical files
to read. Simulation uses just the RTL inputs.
