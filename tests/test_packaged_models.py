"""Resolve RTL models embedded in a component package or available on shared storage."""

import json
from pathlib import Path

import pytest

from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from vectra._internal.dependency_graph import Graph
from vectra.api.catalog import Catalog
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.records import ComponentKind, LocalRecord, Ref
from vectra.api.rtl import RtlMetadata, RtlPackage, source_list
from vectra.testing import LocalServer, Sandbox, git_repository, git_upstream

_TECH = Ref("demo.techlib.tech.library/1.0")


def _publish_techlib(catalog: Catalog, directory: Path, shared: Path) -> Ref:
    path = write_rtl_recipe(
        directory,
        _TECH,
        "    track_sources = False\n"
        "    rtl = RtlMetadata(RtlKind.TECHLIB)\n"
        "    artifacts = {\n"
        "        'rtl/modules.yml': 'rtl/modules.yml',\n"
        "        'rtl/support.sv': 'rtl/support.sv',\n"
        "    }\n",
    )
    rtl = directory / "rtl"
    rtl.mkdir()
    (rtl / "modules.yml").write_text(f"""modules:
  stdcells:
    exported: true
    rtl_src:
      - support.sv
      - {{path: '{shared / "stdcells.sv"}', when: SIM}}
    incdirs: ['{shared / "include"}']
""")
    (rtl / "support.sv").write_text("module support; endmodule\n")

    recipe = locked_recipe(catalog, path)
    record = recipe.record
    record.files.update(
        {"rtl/stdcells.sv": shared / "stdcells.sv", "stdcells.gds": shared / "stdcells.gds"}
    )
    record.external_names = frozenset({"rtl/stdcells.sv", "stdcells.gds"})
    return recipe.publish(catalog, record=record).ref


@pytest.mark.conan_remote
def test_external_library_models_use_the_standard_modules_import(
    catalog: Catalog, conan_server: LocalServer, tmp_path: Path
) -> None:
    shared = tmp_path / "shared"
    (shared / "include").mkdir(parents=True)
    (shared / "stdcells.sv").write_text("module stdcells; endmodule\n")
    (shared / "stdcells.gds").write_bytes(b"shared layout")
    techlib = _publish_techlib(catalog, tmp_path / "techlib", shared)

    exported = catalog._client.cache_path(str(techlib)) / "record.json"
    assert set(json.loads(exported.read_text())["file_digests"]) == {
        "rtl/modules.yml",
        "rtl/support.sv",
    }

    reader = Catalog(conan_server.configure(tmp_path / "consumer-cache"))
    root = tmp_path / "consumer"
    path = write_rtl_recipe(
        root, Ref("demo.test/1.0"), '    requires_packages = ("demo.techlib.tech.library/1.0",)\n'
    )
    (root / "modules.yml").write_text("""modules:
  top:
    deps:
      external:
        - {name: demo.techlib, imports: [stdcells], targets: [SIM]}
""")
    project = locked_recipe(reader, path)
    package = reader.get_result(techlib, "library")
    assert RtlPackage(package).metadata == RtlMetadata(ComponentKind.TECHLIB)
    assert package.source is None
    assert package.files["rtl/stdcells.sv"] == shared / "stdcells.sv"
    assert package.files["stdcells.gds"] == shared / "stdcells.gds"

    sources = source_list(reader, project, "top", exclude_macros=True)
    assert sources.files == (package.files["rtl/support.sv"], shared / "stdcells.sv")
    assert sources.incdirs == (shared / "include",)
    assert sources.macros == ()

    (shared / "stdcells.sv").unlink()
    with pytest.raises(InvalidPackage, match=r"Missing source path.*shared/stdcells\.sv"):
        source_list(reader, project, "top")


@pytest.mark.conan_remote
@pytest.mark.parametrize(
    ("coordinates", "fields"),
    [
        pytest.param(
            "demo.soc/1.0", "    rtl = RtlMetadata(RtlKind.HARD_MACRO, top='soc')\n", id="rtl"
        ),
        pytest.param(
            "demo.sram.mem.result/1.0",
            "    track_sources = False\n"
            "    rtl = RtlMetadata(RtlKind.COMPILED_MEMORY, top='sram')\n",
            id="memory",
        ),
    ],
)
def test_primary_pins_its_technology_library_from_its_lockfile(
    catalog: Catalog, tmp_path: Path, coordinates: str, fields: str
) -> None:
    original = _publish_techlib(catalog, tmp_path / "old-library", tmp_path / "shared-old")
    path = write_rtl_recipe(
        tmp_path / "project",
        Ref(coordinates),
        fields + "    requires_packages = ('demo.techlib.tech.library/1.0',)\n",
    )
    recipe = locked_recipe(catalog, path)
    if recipe.track_sources:
        git_upstream(git_repository(path.parent), tmp_path / "origin.git")
    newer = _publish_techlib(catalog, tmp_path / "new-library", tmp_path / "shared-new")
    assert original != newer

    for dependencies in ((), (original, Ref("demo.undeclared/1.0"))):
        with pytest.raises(InvalidPackage, match="must publish its declared dependencies"):
            recipe.publish(catalog, dependencies=dependencies)
    primary = recipe.publish(catalog)

    rtl = RtlPackage(primary)
    assert tuple(
        record.ref for record in rtl.dependencies(catalog, kind=ComponentKind.TECHLIB)
    ) == (original,)
    with pytest.raises(Conflict):
        Graph(
            catalog,
            LocalRecord(Ref("demo.consumer/1.0")),
            dependencies=(primary.ref, newer),
        )


@pytest.mark.conan_remote
def test_component_dependencies_download_only_matching_packages(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "selective-dependencies", namespace="demo")
    data = env.publish(env.package(Ref("demo.data/1.0"), files={"data.txt": "dependency"}))
    library = env.package(_TECH, files={"technology.lef": "library"})
    library.component_kind = ComponentKind.TECHLIB
    technology = env.publish(library, dependencies=(data.ref,))
    design = env.package(Ref("demo.soc/1.0"), sources={"soc.sv": "module soc; endmodule\n"})
    design.component_kind = ComponentKind.HARD_MACRO
    soc = env.publish(design, dependencies=(technology.ref,))
    reader = env.new_catalog()

    with trace_operations() as trace:
        (selected,) = RtlPackage(soc).dependencies(reader, kind=ComponentKind.TECHLIB)

    assert selected.ref == technology.ref
    assert selected.files["technology.lef"].read_text() == "library"
    assert trace.package_downloads == 1
    assert trace.source_clones == 0
