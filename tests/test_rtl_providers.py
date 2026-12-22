"""Exercise the provider API with two independent published data formats."""

from pathlib import Path

import pytest
from vectra_rtl import BuildContext, RtlResolver, SourceList, source_list

from examples.analog import BehavioralModel, Spice
from examples.analog.rtl import AnalogModels
from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.runtime import Package
from vectra.testing import LocalServer


class IncompatibleModel(BehavioralModel):
    id = BehavioralModel.id
    version = "2.0"


class NewAdapter(AnalogModels):
    interface = IncompatibleModel


class TrackingModels(AnalogModels):
    def sources(self, package: Package, *, target: str, context: BuildContext) -> SourceList:
        assert target == "behavioral"
        assert context["mode"] == "fast"
        return super().sources(package, target=target, context=context)


@pytest.mark.conan_remote
def test_external_provider(conan_server: LocalServer, tmp_path: Path) -> None:
    producer = Catalog(conan_server.configure(tmp_path / "producer"))
    vendor = tmp_path / "vendor"
    write_files(
        vendor,
        {
            "conanfile.py": """from examples.analog import PllRecipe

class Pll(PllRecipe):
    name = "analog-pll"
    version = "1.0"
""",
            "pll.sv": "module pll; endmodule",
            "pll.sp": ".subckt pll out\n.ends",
        },
    )
    release = producer.prepare(locked_recipe(producer, vendor / "conanfile.py")).publish()
    assert set(release.interfaces) == {BehavioralModel.id, Spice.id}
    root = tmp_path / "consumer"
    path = write_rtl_recipe(root, Ref("chip/1.0"), '    requires = ("analog-pll/1.0",)\n')
    write_files(
        root,
        {
            "top.sv": "module chip; pll p(); endmodule",
            "sources.yaml": """filesets: {rtl: {add: [top.sv]}}
targets:
  sim: {filesets: [rtl], dependency_targets: {analog-pll: behavioral}}
  default: {filesets: [rtl]}
""",
        },
    )
    reader = Catalog(conan_server.configure(tmp_path / "consumer-home"))
    project = locked_recipe(reader, path)
    with trace_operations() as trace:
        assert source_list(reader, project).files == (root / "top.sv",)
        with pytest.raises(
            InvalidPackage, match=r"Incompatible interface example\.analog\.behavioral"
        ):
            source_list(reader, project, resolver=RtlResolver(providers=(NewAdapter(),)))
        with pytest.raises(InvalidPackage, match="Multiple RTL providers for analog-pll"):
            source_list(
                reader, project, resolver=RtlResolver(providers=(AnalogModels(), TrackingModels()))
            )
    assert trace.package_downloads == 0
    inputs = source_list(
        reader,
        project,
        target="sim",
        context=BuildContext(mode="fast"),
        resolver=RtlResolver(providers=(TrackingModels(),)),
    )
    assert [path.name for path in inputs.files] == ["pll.sv", "top.sv"]
    assert inputs.files_for(release.ref) == inputs.files[:1]
    assert inputs.files[0].read_text() == "module pll; endmodule"
    assert Spice(reader.get(release.ref)).circuit.read_text().startswith(".subckt")
