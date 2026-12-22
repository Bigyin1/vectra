"""Use independent extension contracts and queries without the example flow."""

from pathlib import Path

import pytest
import vectra_physical as physical
from vectra_dft import ScanTcl, scan_tcl
from vectra_dft.physical import simulation_inputs

from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.packages.metadata import InterfaceData
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Record, Ref
from vectra.testing import LocalServer


def _library(env: Sandbox, name: str, corner: str, *dependencies: Ref) -> Ref:
    publication = env.package(
        Ref(f"{name}/1.0"), files={"table.lib": name, "abstract.lef": name, "data.gds": name}
    )
    publication.interfaces = {
        physical.TimingModels.id: InterfaceData(
            version="1.0", artifacts={"liberty": "table.lib"}, metadata={"corner": corner}
        ),
        physical.PhysicalLayout.id: InterfaceData(
            version="1.0", artifacts={"lef": "abstract.lef", "gds": "data.gds"}
        ),
    }
    return env.publish(publication, dependencies=dependencies).ref


@pytest.mark.conan_remote
def test_physical_queries_filter_before_fetching(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path)
    leaf = _library(env, "nested", "ss")
    parent = _library(env, "parent", "ff", leaf)
    wrapper = env.publish(env.package(Ref("wrapper/1.0")), dependencies=(leaf,))
    top = env.publish(env.package(Ref("design/1.0")), dependencies=(parent, wrapper.ref))
    context = Catalog(conan_server.configure(tmp_path / "consumer")).context(top.ref)
    inputs = context.dependencies
    with trace_operations() as fetch:
        assert not physical.libraries(inputs, corner="ss")
        assert not fetch.commands
        (model,) = physical.libraries(inputs, corner="ss", transitive=True)
        assert model.liberty.read_text() == "nested"
        assert fetch.downloaded_packages == ("nested",)
    assert [item.ref for item in physical.layouts(inputs)] == [parent]
    assert [item.ref for item in physical.layouts(inputs, transitive=True)] == [leaf, parent]
    assert [item.ref for item in physical.libraries(inputs, transitive=True)] == [leaf, parent]


def test_unrelated_artifact_cannot_supply_atpg_data() -> None:
    role = physical.ATPG_SIMULATION_DATA
    record = Record(
        Ref("cpu--pnr/1.0"),
        file_names=("other.json",),
        interfaces={
            physical.RoutedDesign.id: InterfaceData(version="2.1"),
            physical.PhysicalLayout.id: InterfaceData(version="1.0"),
            physical.TimingModels.id: InterfaceData(version="1.0"),
            "other": InterfaceData(version="1.0", artifacts={role: "other.json"}),
        },
    )
    result = physical.PnRResult(record)
    assert result.has_output(role)
    assert result.atpg_simulation_data is None


@pytest.mark.conan_remote
@pytest.mark.parametrize("with_atpg", [False, True])
def test_simulation_needs_only_routed_design(
    conan_server: LocalServer, tmp_path: Path, with_atpg: bool
) -> None:
    env = Sandbox(conan_server, tmp_path / "producer")
    item = env.package(Ref("route/1.0"), files={"impl.v": "netlist", "setup.json": "setup"})
    roles = {"routed-netlist": "impl.v"}
    if with_atpg:
        roles[physical.ATPG_SIMULATION_DATA] = "setup.json"
    item.interfaces = {physical.RoutedDesign.id: InterfaceData(version="2.1", artifacts=roles)}
    env.publish(item)
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import Input, PackageRecipe
from vectra_physical import RoutedDesign

class Recipe(PackageRecipe):
    name = "vectors"
    version = "1.0"

    @classmethod
    def resolve_inputs(cls):
        yield Input("route/1.0", RoutedDesign, "build", group="implementation")
""")
    reader = env.new_catalog()
    recipe = locked_recipe(reader, path)
    with trace_operations() as trace:
        ctx = reader.prepare(recipe).context
        layout = ctx.build_inputs.group("implementation").one(physical.RoutedDesign)
        if not with_atpg:
            with pytest.raises(InvalidPackage, match=r"route/1\.0.*lacks ATPG"):
                simulation_inputs(layout)
            assert trace.package_downloads == 0
            return
        simulation = simulation_inputs(layout)
        assert trace.package_downloads == 0
        assert simulation.atpg_data.read_text() == "setup"
        assert simulation.routed_netlist.read_text() == "netlist"
        assert trace.downloaded_packages == ("route",)


@pytest.mark.conan_remote
def test_scan_tcl_uses_only_the_supplied_group(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path / "producer")
    env.publish(env.package(Ref("logic/1.0"), files={"logic.v": "netlist"}))
    for name in ("first", "second"):
        item = env.package(Ref(f"{name}/1.0"), files={"scan.tcl": name})
        item.interfaces = {
            ScanTcl.id: InterfaceData(version="1.0", artifacts={"scan-tcl": "scan.tcl"})
        }
        env.publish(item)
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package
from vectra_dft import ScanTcl

class Recipe(PackageRecipe):
    name = "route"
    version = "1.0"

    @classmethod
    def resolve_inputs(cls):
        yield Input("logic/1.0", Package, "build")
        yield Input("first/1.0", ScanTcl, "build", group="constraints")
        yield Input("second/1.0", ScanTcl, "build", group="other")
""")
    reader = env.new_catalog()
    ctx = reader.prepare(locked_recipe(reader, path)).context
    inputs = ctx.build_inputs
    netlist = inputs["logic"]
    with trace_operations() as trace:
        assert scan_tcl(ctx, netlist, scripts=inputs.group("empty")) is None
        with pytest.raises(InvalidPackage, match="at most one Scan Tcl"):
            scan_tcl(ctx, netlist, scripts=inputs)
        with pytest.raises(InvalidPackage, match=r"first/1.0.*does not depend on logic/1.0"):
            scan_tcl(ctx, netlist, scripts=inputs.group("constraints"))
    assert not trace.commands
