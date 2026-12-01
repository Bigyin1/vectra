"""Backend stage definitions and macro artifact inputs."""

from functools import partial

from coreref.api.catalog import Catalog
from coreref.api.records import Ref
from coreref.api.rtl import macro_artifacts, source_list

from ..runtime import ExtraInputs, Stage, input_summary


def _macro_inputs(catalog: Catalog, rtl: Ref, *, suffixes: tuple[str, ...]) -> ExtraInputs:
    sources = source_list(catalog, rtl, exclude_macros=True)
    macros = {
        f"{artifact.ref.namespace}.{artifact.ref.component}": artifact
        for artifact in macro_artifacts(catalog, sources, "lib-lef")
    }
    return {"macros": input_summary(macros, suffixes=suffixes)}, tuple(
        artifact.ref for artifact in macros.values()
    )


STAGES = {
    "synth": Stage(
        ("dft-rtl",),
        "be",
        "netlist",
        ("netlist.v",),
        partial(_macro_inputs, suffixes=(".lib", ".lef")),
    ),
    "route": Stage(
        ("synth", "scan-tcl"),
        "be",
        "lib-lef",
        ("{component}.gds", "{component}.lib", "{component}.lef", "routed.v"),
        partial(_macro_inputs, suffixes=(".lib", ".lef", ".gds")),
    ),
}
