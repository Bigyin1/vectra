# Run RTL tools with Edalize

[RTL quickstart](README.md) · [SourceList](../api/rtl.md#sourcelist) · [Edalize EDAM reference](https://edalize.readthedocs.io/en/latest/edam/api.html)

Install `vectra-rtl[edalize]` in your flow environment. The development
environment already includes Edalize. Install Make and the tools you plan
to run separately. The example uses `iverilog` and `vvp` for simulation
and `verilator` for lint.

## Try the stub flow

In a [prepared SoC RTL checkout](../advanced/stub-run.md), run any of the following.

```sh
vectra-stub-rtl icarus soc_tb --generate-only
vectra-stub-rtl icarus
vectra-stub-rtl icarus soc_trace_tb -t sim-trace
vectra-stub-rtl verilator soc -t lint
```

Both commands accept `--recipe`, `-t/--target`, an optional positional top
and `--generate-only`. Generation writes a Makefile and tool inputs under
`.build/<tool>/<top>/` beside the recipe without invoking Make or the HDL tool.
For example, inspect `.build/icarus/soc_tb/vectra_soc_tb.scr` to see the
compilation order. Use the existing `simulate` and `lint` commands to inspect
the stub reports.

Icarus requires a declared simulation target (default `sim`). With no top
argument it runs every testbench selected by that target. Verilator defaults
to `lint`. Each command resolves the graph once and prepares a separate project
per top. A failure stops the command and leaves the generated files in place.

## Use the Python API

```python
from pathlib import Path

from edalize.flows.sim import Sim
from vectra_rtl.edalize import prepare, to_edam
from vectra_rtl.edalize.adapters import icarus

sources = ctx.sources(target="sim")
for top in sources.tops:
    edam = to_edam(sources, top=top, adapter=icarus)
    edam["flow_options"]["iverilog_options"].append("-Wall")
    project = prepare(Sim, edam, work_dir=Path(".build/icarus") / top)
    project.build()
    project.run()
```

`to_edam` returns a fresh dictionary containing one top, ordered absolute
file paths and Verilog definitions. Bare defines have value `1`. Conflicting
values for a name cannot share an EDAM parameter and raise an error.
The supplied adapters also report defines that Edalize would drop because
their names match backend options, such as `mode` in Verilator.
Explicitly compiled `.svh` and `.vh` stay in the list, as do blackbox models.
Use simple top identifiers. The supplied adapters reject paths containing
spaces or shell syntax because Edalize writes unquoted Make rules.

`prepare` configures the supplied Edalize flow on a copy of the dictionary
and returns the native instance. For lint, use `edalize.flows.lint.Lint`
with `adapters.verilator` and call only `build()`.

## Connect another tool

The optional adapter receives the original `SourceList` and edits the EDAM
dictionary in place. Without an adapter, the caller must supply tool selection,
include paths, library search and compilation mode. These settings depend
on the backend. No registration or change to `sources.yaml` is required.

For example, this flow can generate an Xcelium project for shared-unit inputs.

```python
from vectra_rtl import SourceList
from vectra_rtl.edalize import Edam
from vectra_rtl.edalize.adapters import library_options


def xcelium(sources: SourceList, edam: Edam) -> None:
    if not sources.single_unit:
        raise ValueError("This example requires a shared compilation unit")
    edam["flow_options"] = {
        "tool": "xcelium",
        "xrun_options": [
            "-access",
            "+rwc",
            *(f"+incdir+{path}" for path in sources.incdirs),
            *library_options(sources.vlibs),
        ],
    }


edam = to_edam(sources, top="soc_tb", adapter=xcelium)
project = prepare(Sim, edam, work_dir=Path(".build/xcelium/soc_tb"))
```

`library_options` preserves lookup order and emits `-y` for directories and
`-v` for files. Icarus uses `file_flag="-l"` and adds `.sv` to the library
search extensions. Its adapter enables SystemVerilog 2012 and adds `-u` for
separate units. The Verilator lint adapter supports shared units only.
Icarus rebuilds on every `build()` because changes inside include and library
directories can be invisible to Make.
