"""Order package files and check the resulting compilation inputs."""

from json import dumps
from pathlib import Path
from unittest.mock import patch

import pytest
from vectra_rtl import SourceList, sort_packages, source_list
from vectra_rtl._internal.slang.pipeline import check_sources

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.records import Ref
from vectra.testing.configuration import configured_home


@pytest.fixture(autouse=True)
def require_pyslang() -> None:
    pytest.importorskip("pyslang")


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
            "sort_packages": False,
            "filesets": {name: {"add": entries} for name, entries in groups.items()},
            "targets": {"synth": {"filesets": list(groups), "tops": ["top"]}},
        }
    )
    write_files(root, {**files, "sources.yaml": manifest})
    catalog = Catalog(configured_home(tmp_path / "conan"))
    return source_list(catalog, locked_recipe(catalog, path), target="synth")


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
    assert not check_sources(ordered).diagnostics


def test_directory_reparse_preserves_errors_and_non_utf8_comments(tmp_path: Path) -> None:
    files = write_files(
        tmp_path,
        {
            "top.sv": "module top; missing m(); leaf l(); endmodule\n",
            "pkg.sv": b"// Caf\xe9\npackage p; endpackage\n",
            "spare.sv": "module spare; endmodule\n",
            "cells/leaf.v": "module leaf; endmodule\n",
        },
    )
    inputs = SourceList(
        (files["top.sv"], files["pkg.sv"], files["spare.sv"]),
        "sim",
        tops=("top",),
        vlibs=(tmp_path / "cells",),
    )
    ordered = sort_packages(inputs)
    assert ordered.files == (files["pkg.sv"], files["top.sv"], files["spare.sv"])
    assert "unknown module 'missing'" in check_sources(ordered).diagnostics[0]


@pytest.mark.parametrize("add", [("rtl",), ("rtl/*.sv",)])
def test_headers_require_explicit_inputs(tmp_path: Path, add: tuple[str, ...]) -> None:
    inputs = _project_sources(
        tmp_path,
        add,
        {
            "rtl/top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "rtl/defs.svh": "`define WIDTH 4\n",
        },
    )
    assert not inputs.incdirs
    ordered = sort_packages(inputs)
    assert ordered.files == inputs.files
    assert "WIDTH" in check_sources(ordered).diagnostics[0]
    assert [path.name for path in inputs.files] == ["top.sv"]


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


@pytest.mark.parametrize(("header", "use"), [("defs.svh", "import words::*;"), ("defs.vh", "")])
def test_standalone_header_in_same_fileset_follows_packages(
    tmp_path: Path, header: str, use: str
) -> None:
    inputs = _project_sources(
        tmp_path,
        (header, "*.sv"),
        {
            header: use + "\n",
            "top.sv": "module top; import words::*; word_t data; endmodule\n",
            "words.sv": "package words; typedef logic word_t; endpackage\n",
        },
    )
    ordered = sort_packages(inputs)
    assert [p.name for p in ordered.files] == ["words.sv", header, "top.sv"]
    assert not check_sources(ordered).diagnostics


@pytest.mark.parametrize("first", ["core", "core/*.sv"])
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
            "logic/types/z.sv": "package ports; import words::*; "
            "typedef word_t port_t; endpackage\n",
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
    assert not check_sources(ordered).diagnostics
    assert sort_packages(ordered) == ordered


@pytest.mark.parametrize(
    "add",
    [
        ("top.sv", "words.sv"),
        ("t*.sv", "w*.sv"),
        ("*.sv",),
    ],
)
def test_package_moves_across_entries_in_one_fileset(tmp_path: Path, add: tuple[str, ...]) -> None:
    inputs = _project_sources(
        tmp_path,
        add,
        {
            "top.sv": "module top; import words::*; word_t value; endmodule\n",
            "words.sv": "package words; typedef logic word_t; endpackage\n",
        },
    )
    assert [path.name for path in inputs.files] == ["top.sv", "words.sv"]
    ordered = sort_packages(inputs)
    assert ordered.files == inputs.files[::-1]
    assert ordered.package_files == ordered.files[:1]
    assert not check_sources(ordered).diagnostics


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
    with patch("pyslang.driver.Driver") as driver:
        assert sort_packages(inputs).files == inputs.files
        driver.assert_not_called()
    assert inputs.package_files == (inputs.files[1],)
