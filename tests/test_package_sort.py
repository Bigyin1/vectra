"""File Set boundaries and package ordering without an HDL compiler."""

from json import dumps
from pathlib import Path

import pytest

from tests.fixture_git import write_files
from tests.helpers import MANUAL_ORDER, locked_recipe, write_rtl_recipe
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.rtl.inputs import source_list
from vectra._internal.rtl.model import SourceList
from vectra._internal.rtl.resolution.ordering import sort_packages
from vectra.testing.configuration import configured_home


def _project_sources(
    tmp_path: Path,
    add: tuple[str, ...] | dict[str, tuple[str, ...]],
    files: dict[str, str],
) -> SourceList:
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    groups = {"rtl": add} if isinstance(add, tuple) else add
    manifest = dumps(
        {
            "filesets": {name: {"add": entries} for name, entries in groups.items()},
            "targets": {"synth": {"filesets": list(groups), "tops": ["top"]}},
        }
    )
    write_files(root, {**files, "sources.yaml": manifest})
    catalog = Catalog(configured_home(tmp_path / "conan"))
    return source_list(catalog, locked_recipe(catalog, path), target="synth", config=MANUAL_ORDER)


def test_explicit_package_sorts_with_glob_without_duplication(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("words.sv", "*.sv"),
        {
            "words.sv": "package words; import base::*; typedef data_t word_t; endpackage\n",
            "a_top.sv": "module top; words::word_t value; endmodule\n",
            "z_base.sv": "package base; typedef logic data_t; endpackage\n",
        },
    )
    ordered = sort_packages(sources)
    assert tuple(path.name for path in ordered.files) == ("z_base.sv", "words.sv", "a_top.sv")


def test_only_package_imports_create_edges(tmp_path: Path) -> None:
    paths = write_files(
        tmp_path,
        {
            "top.sv": 'module top; string msg = "package fake;"; endmodule\n',
            "consumer.sv": "package automatic consumer; import a::*, b::t; endpackage\n",
            "a.svh": b"// Caf\xe9\npackage a; /* import consumer::*; */ endpackage\n",
            "b.vh": "package b; typedef int t;\n`define UNUSED import consumer::*;\nendpackage\n",
            "leaf.sv": "// package ignored;\nmodule leaf; endmodule\n",
        },
    )
    ordered = sort_packages(SourceList(tuple(paths.values()), "synth"))
    assert ordered.package_files == (paths["a.svh"], paths["b.vh"], paths["consumer.sv"])
    assert ordered.files == (*ordered.package_files, paths["top.sv"], paths["leaf.sv"])


def test_sort_preserves_non_package_order(tmp_path: Path) -> None:
    inputs = _project_sources(
        tmp_path,
        ("defines.svh", "leaf.sv", "rtl/*.sv*", "spare.sv"),
        {
            "defines.svh": "`define WIDTH 4\n",
            "leaf.sv": "module leaf; logic [`WIDTH-1:0] value; endmodule\n",
            "rtl/top.sv": "module top; import words::*; word_t value; leaf child(); endmodule\n",
            "rtl/z_pkg.svh": "package words; typedef logic word_t; endpackage\n",
            "spare.sv": "module spare; endmodule\n",
        },
    )
    ordered = sort_packages(inputs)
    assert [path.name for path in ordered.files] == [
        "z_pkg.svh",
        "defines.svh",
        "leaf.sv",
        "top.sv",
        "spare.sv",
    ]


@pytest.mark.parametrize("first", ["core", "core/*.sv", "core/*"])
def test_sort_across_entries_preserves_an_earlier_macro_fileset(tmp_path: Path, first: str) -> None:
    inputs = _project_sources(
        tmp_path,
        {"prelude": ("defs.svh",), "rtl": ("aliases.vh", "logic/**/*.sv", first, "top.sv")},
        {
            "defs.svh": "`define WIDTH 4\n",
            "core/a.sv": "package words; import base::*; typedef data_t word_t; endpackage\n",
            "core/z.sv": "package base; typedef logic [`WIDTH-1:0] data_t; endpackage\n",
            "aliases.vh": "typedef words::word_t alias_t;\n",
            "logic/a.sv": "module leaf; import ports::*; port_t port; alias_t copy; endmodule\n",
            "logic/types/z.sv": (
                "package ports; import words::*; typedef word_t port_t; endpackage\n"
            ),
            "top.sv": "module top; leaf child(); endmodule\n",
        },
    )
    ordered = sort_packages(inputs)
    assert [p.relative_to(tmp_path / "project").as_posix() for p in ordered.files] == [
        "defs.svh",
        "core/z.sv",
        "core/a.sv",
        "logic/types/z.sv",
        "aliases.vh",
        "logic/a.sv",
        "top.sv",
    ]
    assert sort_packages(ordered) == ordered


def test_fileset_boundary_preserves_a_forward_reference(tmp_path: Path) -> None:
    inputs = _project_sources(
        tmp_path,
        {"consumer": ("top.sv",), "library": ("*.sv",)},
        {
            "top.sv": "module top; import words::*; word_t value; endmodule\n",
            "words.sv": "package words; typedef logic word_t; endpackage\n",
        },
    )
    assert [p.name for p in inputs.files] == ["top.sv", "words.sv"]
    assert sort_packages(inputs).files == inputs.files


def test_package_dependencies_ignore_modules_in_the_same_file(tmp_path: Path) -> None:
    paths = write_files(
        tmp_path,
        {
            "top.sv": "module top; endmodule\n",
            "first.sv": "package first; endpackage\nmodule helper; import second::*; endmodule\n",
            "second.sv": "package second; import first::*; endpackage\n",
            "unused.sv": "package unused; endpackage\n",
        },
    )
    inputs = SourceList(tuple(paths.values()), "synth", tops=("top",))
    ordered = sort_packages(inputs)
    assert [path.name for path in ordered.files] == ["first.sv", "second.sv", "unused.sv", "top.sv"]
    assert sort_packages(ordered) == ordered
