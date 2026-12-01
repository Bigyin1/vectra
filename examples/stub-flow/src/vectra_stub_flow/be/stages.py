"""Backend stage definitions and macro artifact inputs."""

from functools import partial

from vectra.api.catalog import Catalog
from vectra.api.records import JSON, Ref
from vectra.api.rtl import macro_artifacts, source_list

from ..packages import ArtifactType, DftRtlPackage, LayoutPackage, NetlistPackage, ScanTclPackage
from ..runtime import ExtraInputs, Stage, input_summary


def _macro_inputs(catalog: Catalog, rtl: Ref, *, with_gds: bool) -> ExtraInputs:
    sources = source_list(catalog, rtl, exclude_macros=True)
    macros = (
        LayoutPackage(record)
        for record in macro_artifacts(catalog, sources, ArtifactType.LAYOUT.value)
    )
    inputs: dict[str, JSON] = {}
    refs = []
    for macro in macros:
        abstracts = (macro.liberty, macro.lef)
        files = (*abstracts, macro.gds) if with_gds else abstracts
        component = f"{macro.ref.namespace}.{macro.ref.component}"
        inputs[component] = input_summary(macro, {path.name: path for path in files})
        refs.append(macro.ref)
    return {"macros": inputs}, tuple(refs)


STAGES = (
    Stage(NetlistPackage, (DftRtlPackage,), partial(_macro_inputs, with_gds=False)),
    Stage(LayoutPackage, (NetlistPackage, ScanTclPackage), partial(_macro_inputs, with_gds=True)),
)
