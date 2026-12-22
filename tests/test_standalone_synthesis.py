"""Run the example synthesizer without installing the project flow."""

import json
from pathlib import Path

import pytest
from vectra_physical import Netlist, TimingModels
from vectra_rtl import RtlSources, SourceList
from vectra_stub_tools.synthesis import SynthesisInputs, synthesize

from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.packages.metadata import InterfaceData
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.testing import LocalServer


def test_synthesizer_accepts_files_without_an_execution(tmp_path: Path) -> None:
    inputs = SynthesisInputs(sources=SourceList((tmp_path / "core.sv",), "synth"))
    result = synthesize(inputs, tmp_path)
    output = result.outputs[Netlist.netlist.role]
    assert json.loads(output.read_text())["tool_inputs"]["rtl"] == ["core.sv"]


@pytest.mark.conan_remote
def test_synthesis_without_component_naming(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path / "producer")
    env.publish(
        env.package(
            Ref("core/1.0"),
            sources={
                "core.sv": "module core; endmodule",
                "sources.yaml": (
                    "filesets: {rtl: {add: [core.sv]}}\ntargets: {synth: {filesets: [rtl]}}"
                ),
            },
        )
    )
    tech = env.package(Ref("library/1.0"), files={"fast.lib": "timing"})
    tech.interfaces = {
        TimingModels.id: InterfaceData(version="1.0", artifacts={"liberty": "fast.lib"}),
        RtlSources.id: InterfaceData(version="1.0"),
    }
    env.publish(tech)
    env.publish(env.package(Ref("unused/1.0"), files={"extra.txt": "unused"}))
    path = tmp_path / "conanfile.py"
    source = """from vectra.api.recipes import Input
from vectra.api.runtime import Package
from vectra_physical import TimingModels
from vectra_rtl import RtlSources
from vectra_stub_tools.synthesis import SynthesisRecipe

class Recipe(SynthesisRecipe):
    name = "mapped"
    version = "1.0"
    inputs = (
        Input("core/1.0", RtlSources, "build"),
        Input("library/1.0", TimingModels, "build"),
        Input("unused/1.0", Package, "build"),
    )
"""
    reader = env.new_catalog()
    path.write_text(source.replace(", TimingModels,", ", RtlSources,"))
    bad = locked_recipe(reader, path)
    with (
        trace_operations() as trace,
        pytest.raises(InvalidPackage, match=r"one declared RtlSources.*core.*library"),
    ):
        reader.prepare(bad).run()
    assert trace.package_downloads == trace.source_clones == 0

    path.write_text(source)
    execution = reader.prepare(locked_recipe(reader, path))
    with trace_operations() as fetch:
        release = execution.run_and_publish()
    assert "unused" not in fetch.downloaded_packages
    netlist = Netlist(reader.get(release.ref))
    report = json.loads(netlist.netlist.read_text())["tool_inputs"]
    assert report["rtl"] == ["core.sv"]
    assert report["techlib_liberty"] == ["fast.lib"]
    assert not reader.context(release.ref).dependencies
