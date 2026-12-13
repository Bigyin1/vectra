"""Order single-unit RTL files using PySlang and source-list intent."""

from json import dumps
from pathlib import Path

import pytest

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.rtl import SourceList, source_list
from vectra.api.single_unit import narrow_single_unit, sort_packages, validate_single_unit
from vectra.testing.configuration import configured_home


@pytest.fixture(autouse=True)
def require_pyslang() -> None:
    pytest.importorskip("pyslang")


def _project_sources(
    tmp_path: Path,
    add: tuple[str, ...],
    files: dict[str, str],
    *,
    incdirs: tuple[str, ...] | None = None,
    tops: tuple[str, ...] = ("top",),
) -> SourceList:
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    include_dirs = "" if incdirs is None else f"\n    incdirs: {dumps(incdirs)}"
    manifest = f"""\
filesets:
  rtl:
    add: {dumps(add)}{include_dirs}
targets:
  synth: {{filesets: [rtl], tops: {dumps(tops)}}}
"""
    write_files(root, {**files, "sources.yaml": manifest})
    catalog = Catalog(configured_home(tmp_path / "conan"))
    return source_list(catalog, locked_recipe(catalog, path), target="synth", single_unit=True)


def test_order_puts_package_before_active_import(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv",),
        {
            "a_top.sv": "module top; import config_pkg::*; word_t value; endmodule\n",
            "z_config_pkg.sv": "package config_pkg; typedef logic word_t; endpackage\n",
        },
    )
    assert sources.files[0].name == "a_top.sv"

    ordered = sort_packages(sources)

    assert tuple(path.name for path in ordered.files) == ("z_config_pkg.sv", "a_top.sv")
    assert tuple(path.name for path in ordered.package_files) == ("z_config_pkg.sv",)
    assert not validate_single_unit(ordered).diagnostics


def test_order_ignores_package_import_in_inactive_branch(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("top.sv", "config_pkg.sv"),
        {
            "top.sv": "module top;\n`ifdef FEATURE\nimport config_pkg::*;\n`endif\nendmodule\n",
            "config_pkg.sv": "package config_pkg; typedef logic word_t; endpackage\n",
        },
    )

    assert sort_packages(sources) == sources


def test_order_reports_active_syntax_change_after_package_reorder(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv",),
        {
            "a_top.sv": (
                "module top; import config_pkg::*;\n"
                "`ifdef FEATURE\nwire enabled;\n`endif\nendmodule\n"
            ),
            "z_config.sv": "`define FEATURE\npackage config_pkg; endpackage\n",
        },
    )
    assert not validate_single_unit(sources).diagnostics

    with pytest.raises(InvalidPackage, match=r"changes active syntax"):
        sort_packages(sources)


def test_order_keeps_independent_files_and_composes_with_narrowing(tmp_path: Path) -> None:
    files = write_files(
        tmp_path,
        {
            "top.sv": "module top; cell_model used(); endmodule\n",
            "spare.sv": "module spare; endmodule\n",
            "cell_model.sv": "module cell_model; endmodule\n",
        },
    )
    sources = SourceList(tuple(files.values()), "synth", tops=("top",), defines=("BUILD=1",))

    ordered = sort_packages(sources)

    assert ordered == sources
    assert not validate_single_unit(ordered).diagnostics
    narrowed = narrow_single_unit(ordered)
    assert narrowed.files == (files["top.sv"], files["cell_model.sv"])
    assert narrowed.tops == sources.tops
    assert narrowed.defines == sources.defines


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
    assert "WIDTH" in validate_single_unit(ordered).diagnostics[0]
    assert [path.name for path in inputs.files] == ["top.sv"]


def test_sort_and_narrow_preserve_non_package_order(tmp_path: Path) -> None:
    inputs = _project_sources(
        tmp_path,
        ("defines.svh", "leaf.sv", "top.sv", "pkg.svh", "spare.sv"),
        {
            "defines.svh": "`define WIDTH 4\n",
            "leaf.sv": "module leaf; logic [`WIDTH-1:0] value; endmodule\n",
            "top.sv": "module top; import words::*; word_t value; leaf child(); endmodule\n",
            "pkg.svh": "package words; typedef logic word_t; endpackage\n",
            "spare.sv": "module spare; endmodule\n",
        },
    )
    ordered = sort_packages(inputs)
    assert [path.name for path in ordered.files] == [
        "defines.svh",
        "leaf.sv",
        "pkg.svh",
        "top.sv",
        "spare.sv",
    ]
    assert sort_packages(inputs, narrow=True) == narrow_single_unit(ordered)
    assert narrow_single_unit(ordered).files == ordered.files[:-1]


def test_timescales_do_not_block_an_unchanged_glob(tmp_path: Path) -> None:
    files = {
        "a.svh": "`timescale 1ns/1ps\n`define WIDTH 3\n",
        "b.svh": "`timescale 1ps/1ps\n`define DEPTH 12\n",
        "top.sv": "module top; logic [`WIDTH:0] x; logic [`DEPTH:0] y; "
        "localparam time DELAY = 1ns; endmodule\n",
    }
    inputs = _project_sources(tmp_path / "auto", ("*.sv*",), files)
    assert sort_packages(inputs).files == inputs.files
    manual = _project_sources(tmp_path / "manual", ("b.svh", "a.svh", "*.sv"), files)
    assert sort_packages(manual).files == manual.files


@pytest.mark.parametrize("header", ["defs.svh", "defs.vh"])
@pytest.mark.parametrize("add_glob", [False, True])
def test_package_cannot_pass_a_compiled_header(
    tmp_path: Path, header: str, *, add_glob: bool
) -> None:
    inputs = _project_sources(
        tmp_path,
        ("top.sv", "defs.*" if add_glob else header, "words.sv"),
        {
            "top.sv": "module top; import words::*; endmodule\n",
            header: "`define WIDTH 4\n",
            "words.sv": "package words; typedef logic word_t; endpackage\n",
        },
    )
    with pytest.raises(InvalidPackage, match="compiled header") as caught:
        sort_packages(inputs)
    assert all(term in str(caught.value) for term in (header, "top.sv", "words.sv", "sources.yaml"))


@pytest.mark.parametrize("use", ["import words::*;", "typedef words::word_t alias_t;"])
@pytest.mark.parametrize("top_import", ["words", "base"])
def test_header_allows_its_own_package_and_prerequisites(
    tmp_path: Path, use: str, top_import: str
) -> None:
    inputs = _project_sources(
        tmp_path,
        ("top.sv", "aliases.svh", "words.svh", "base.sv"),
        {
            "top.sv": f"module top; import {top_import}::*; endmodule\n",
            "aliases.svh": use + "\n",
            "words.svh": "package words; import base::*; typedef bit_t word_t; endpackage\n",
            "base.sv": "package base; typedef logic bit_t; endpackage\n",
        },
    )
    result = sort_packages(inputs)
    expected = (
        ["base.sv", "words.svh", "top.sv", "aliases.svh"]
        if top_import == "words"
        else ["base.sv", "top.sv", "words.svh", "aliases.svh"]
    )
    assert [p.name for p in result.files] == expected
    assert not validate_single_unit(result).diagnostics


def test_unrelated_or_inactive_import_does_not_authorize_a_move(tmp_path: Path) -> None:
    inputs = _project_sources(
        tmp_path,
        ("other.sv", "top.sv", "defs.svh", "words.sv"),
        {
            "other.sv": "package other; endpackage\n",
            "top.sv": "module top; import words::*; endmodule\n",
            "defs.svh": "import other::*;\n`ifdef OFF\nimport words::*;\n`endif\n",
            "words.sv": "package words; endpackage\n",
        },
    )
    with pytest.raises(InvalidPackage, match=r"compiled header .*defs\.svh"):
        sort_packages(inputs)


def test_header_import_cannot_pull_a_package_across_another_header(tmp_path: Path) -> None:
    inputs = _project_sources(
        tmp_path,
        ("aliases.svh", "settings.vh", "words.sv", "top.sv"),
        {
            "aliases.svh": "import words::*;\n",
            "settings.vh": "`define WIDTH 8\n",
            "words.sv": "package words; typedef logic [`WIDTH-1:0] word_t; endpackage\n",
            "top.sv": "module top; word_t data; endmodule\n",
        },
    )
    with pytest.raises(InvalidPackage, match=r"compiled header .*settings\.vh"):
        sort_packages(inputs)
