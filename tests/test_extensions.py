"""Use independent extension contracts and queries without the example flow."""

from pathlib import Path

import pytest
import vectra_physical as physical

from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.packages.metadata import InterfaceData
from vectra.api.catalog import Catalog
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
