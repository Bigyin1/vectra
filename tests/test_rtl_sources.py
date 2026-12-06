"""Generate source lists from declarations and Conan dependencies."""

import json
from pathlib import Path

import pytest

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.sandbox import Sandbox
from vectra._internal.rtl.manifest import SourcesManifest
from vectra.api import rtl
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home

_MANIFEST = """\
sources: [rtl]
exclude: [rtl/model.sv]
incdirs: [headers, common/include]
packages: [pkg/z_pkg.sv, pkg/a_pkg.sv]
defines: [COMMON]
targets:
  sim:
    sources:
      prepend: [rtl/model.sv]
      add: [tb]
      exclude: [rtl/implementation.sv, tb/unused.sv]
    packages:
      prepend: [extras/first_pkg.sv]
      add: [extras/sim_pkg.sv]
      exclude: [pkg/a_pkg.sv]
    incdirs:
      prepend: [sim/prelude]
      add: [sim/include]
      exclude: [headers]
    defines: [SIM]
    tops: [tb_b, tb_a]
  minimal:
    sources: [rtl/model.sv]
    packages: [extras/sim_pkg.sv]
    incdirs: []
    tops: [model]
  packages-only:
    sources: []
"""


@pytest.fixture
def project(tmp_path: Path) -> tuple[Catalog, RtlRecipe]:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": _MANIFEST,
            "extras/first_pkg.sv": "package first_pkg; endpackage\n",
            "sim/prelude/first.svh": "",
            "extras/sim_pkg.sv": "package sim_pkg; endpackage\n",
            "sim/include/sim.svh": "",
            "common/include/shared.svh": "",
            "headers/config.svh": "`define WIDTH 4\n",
            "rtl/config.svh": "`define LOCAL_WIDTH 8\n",
            "pkg/z_pkg.sv": "package z_pkg; endpackage\n",
            "pkg/a_pkg.sv": "package a_pkg; import z_pkg::*; endpackage\n",
            "rtl/implementation.sv": "module implementation; endmodule\n",
            "rtl/model.sv": "module model; endmodule\n",
            "rtl/unrelated.sv": "a candidate that Vectra does not parse\n",
            "tb/tb_a.sv": "module tb_a; endmodule\n",
            "tb/tb_b.sv": "module tb_b; endmodule\n",
            "tb/unused.sv": "module unused; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, RtlRecipe)
    return catalog, recipe


def test_common_sources_include_the_full_candidate_set(project: tuple[Catalog, RtlRecipe]) -> None:
    catalog, recipe = project
    common = rtl.source_list(catalog, recipe)
    assert tuple(path.name for path in common.files) == (
        "z_pkg.sv",
        "a_pkg.sv",
        "implementation.sv",
        "unrelated.sv",
    )
    assert common.incdirs == (
        recipe.lockfile.parent / "headers",
        recipe.lockfile.parent / "common/include",
    )
    assert common.defines == ("COMMON",)
    assert common.tops == ()
    overridden = rtl.source_list(catalog, recipe, "any_top")
    assert overridden.tops == ("any_top",)
    assert overridden.files == common.files


def test_literal_paths_and_globs_keep_their_declared_order(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": f"""\
sources: [rtl/z_init.SVH, 'rtl/prelude/*.svh', rtl/b_config.sv, 'rtl/*.sv', tail.sv]
packages: ['pkg/z[1].sv', 'pkg/*', end_pkg.sv]
incdirs: [include/z, '{(root / "include").as_posix()}/*', headers]
""",
            "rtl/z_init.SVH": "`define WIDTH 4\n",
            "rtl/prelude/offset.svh": "`define OFFSET 1\n",
            "rtl/b_config.sv": "typedef logic [`WIDTH+`OFFSET-1:0] bus_t;\n",
            "rtl/a_top.sv": "module top; bus_t bus; endmodule\n",
            "tail.sv": "module tail; endmodule\n",
            "pkg/z[1].sv": "package z_pkg; endpackage\n",
            "pkg/a_pkg.sv": "package a_pkg; import z_pkg::*; endpackage\n",
            "pkg/nested/skipped.sv": "package skipped; endpackage\n",
            "end_pkg.sv": "package end_pkg; endpackage\n",
            "include/z/config.svh": "",
            "include/a/config.svh": "",
            "include/skip.svh": "",
            "headers/top.svh": "",
        },
    )
    sources = rtl.source_list(catalog, locked_recipe(catalog, path), "top")
    relative = root.resolve()
    assert tuple(p.relative_to(relative).as_posix() for p in sources.files) == (
        "pkg/z[1].sv",
        "pkg/a_pkg.sv",
        "end_pkg.sv",
        "rtl/z_init.SVH",
        "rtl/prelude/offset.svh",
        "rtl/b_config.sv",
        "rtl/a_top.sv",
        "tail.sv",
    )
    assert sources.incdirs == (relative / "include/z", relative / "include/a", relative / "headers")


def test_target_edits_sources_and_can_provide_multiple_tops(
    project: tuple[Catalog, RtlRecipe],
) -> None:
    catalog, recipe = project
    sim = rtl.source_list(catalog, recipe, target="sim")
    assert tuple(path.name for path in sim.files) == (
        "first_pkg.sv",
        "z_pkg.sv",
        "sim_pkg.sv",
        "model.sv",
        "unrelated.sv",
        "tb_a.sv",
        "tb_b.sv",
    )
    assert sim.incdirs == (
        recipe.lockfile.parent / "sim/prelude",
        recipe.lockfile.parent / "common/include",
        recipe.lockfile.parent / "sim/include",
    )
    assert sim.tops == ("tb_b", "tb_a")
    assert sim.defines == ("COMMON", "SIM")

    benches = rtl.testbench_sources(catalog, recipe, target="sim")
    assert tuple(benches) == ("tb_b", "tb_a")
    assert tuple(sources.tops for sources in benches.values()) == (("tb_b",), ("tb_a",))
    assert all(sources.files == sim.files for sources in benches.values())
    assert tuple(rtl.testbench_sources(catalog, recipe, "tb", target="sim")) == ("tb",)
    with pytest.raises(InvalidPackage, match="Select a testbench top"):
        rtl.testbench_sources(catalog, recipe)


def test_target_can_replace_the_sources_and_keep_the_packages(
    project: tuple[Catalog, RtlRecipe],
) -> None:
    catalog, recipe = project
    minimal = rtl.source_list(catalog, recipe, target="minimal")
    assert tuple(path.name for path in minimal.files) == ("sim_pkg.sv", "model.sv")
    assert minimal.tops == ("model",)
    only = rtl.source_list(catalog, recipe, target="packages-only")
    assert tuple(path.name for path in only.files) == ("z_pkg.sv", "a_pkg.sv")
    assert only.tops == ()
    assert minimal.incdirs == ()
    assert only.incdirs == (
        recipe.lockfile.parent / "headers",
        recipe.lockfile.parent / "common/include",
    )
    with pytest.raises(InvalidPackage, match="Unknown RTL target 'missing'"):
        rtl.source_list(catalog, recipe, target="missing")


@pytest.mark.conan_remote
def test_dependency_packages_and_local_packages_precede_other_rtl(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "sandbox")
    library = env.publish(
        env.package(
            Ref("ip.library/1.0"),
            sources={
                "sources.yaml": "sources: [.]\npackages: [library_pkg.sv]\n",
                "library_pkg.sv": "package library_pkg; endpackage\n",
                "leaf.sv": "module leaf; endmodule\n",
            },
        )
    )
    root = tmp_path / "root"
    path = write_rtl_recipe(
        root, Ref("ip.top/1.0"), '    requires_packages = ("ip.library/1.0",)\n'
    )
    write_files(
        root,
        {
            "sources.yaml": "sources: [.]\npackages: [local_pkg.sv]\n",
            "local_pkg.sv": "package local_pkg; import library_pkg::*; endpackage\n",
            "top.sv": "module top; leaf u(); endmodule\n",
        },
    )
    sources = rtl.source_list(env.catalog, locked_recipe(env.catalog, path))
    assert tuple(file.name for file in sources.files) == (
        "library_pkg.sv",
        "local_pkg.sv",
        "leaf.sv",
        "top.sv",
    )
    assert library.ref.revision is not None


def test_sources_schema_matches_manifest() -> None:
    schema = Path(__file__).resolve().parents[1] / "schemas/sources.schema.json"
    assert json.loads(schema.read_text()) == SourcesManifest.model_json_schema()
