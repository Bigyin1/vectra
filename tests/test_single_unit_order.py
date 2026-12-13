"""Order single-unit RTL files using PySlang and source-list intent."""

from json import dumps
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.fixture_git import write_files
from tests.helpers import MANUAL_ORDER, locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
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
    return source_list(catalog, locked_recipe(catalog, path), target="synth", config=MANUAL_ORDER)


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


def test_glob_cannot_reorder_a_package_already_listed_explicitly(tmp_path: Path) -> None:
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
    assert tuple(path.name for path in ordered.files) == ("words.sv", "z_base.sv", "a_top.sv")
    assert any("base" in msg for msg in validate_single_unit(ordered).order_errors)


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


def test_order_reports_active_syntax_change_after_package_reorder(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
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
    report = validate_single_unit(sources)
    assert "before its declaration" in report.order_errors[0]
    assert not report.design_errors

    assert sort_packages(sources).files == sources.files[::-1]
    assert "changes active syntax" in caplog.text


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
        "defines.svh",
        "leaf.sv",
        "z_pkg.svh",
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
@pytest.mark.parametrize("use", ["", "import words::*;", "typedef words::word_t alias_t;"])
def test_standalone_header_keeps_its_position(tmp_path: Path, header: str, use: str) -> None:
    inputs = _project_sources(
        tmp_path,
        (header, "*.sv"),
        {
            header: "`define WIDTH 4\n" + use + "\n",
            "top.sv": "module top; import words::*; word_t data; endmodule\n",
            "words.sv": "package words; typedef logic [`WIDTH-1:0] word_t; endpackage\n",
        },
    )
    ordered = sort_packages(inputs)
    assert [p.name for p in ordered.files] == [header, "words.sv", "top.sv"]


@pytest.mark.parametrize("first", ["core", "core/*.sv", "core/*"])
def test_each_add_entry_sorts_its_own_packages(tmp_path: Path, first: str) -> None:
    inputs = _project_sources(
        tmp_path,
        ("defs.svh", first, "aliases.vh", "logic/**/*.sv", "top.sv"),
        {
            "defs.svh": "`define WIDTH 4\n",
            "core/a.sv": "package words; import base::*; typedef data_t word_t; endpackage\n",
            "core/z.sv": "package base; typedef logic [`WIDTH-1:0] data_t; endpackage\n",
            "aliases.vh": "typedef words::word_t alias_t;\n",
            "logic/a.sv": "module leaf; import ports::*; port_t port; alias_t copy; endmodule\n",
            "logic/types/z.sv": "package ports; typedef words::word_t port_t; endpackage\n",
            "top.sv": "module top; leaf child(); endmodule\n",
        },
    )
    ordered = sort_packages(inputs)
    assert [p.name for p in ordered.files] == [
        "defs.svh",
        "z.sv",
        "a.sv",
        "aliases.vh",
        "z.sv",
        "a.sv",
        "top.sv",
    ]
    assert not validate_single_unit(ordered).diagnostics
    assert sort_packages(ordered) == ordered


@pytest.mark.parametrize(
    "add",
    [
        ("top.sv", "words.sv"),
        ("t*.sv", "w*.sv"),
        ("top.sv", "*.sv"),
    ],
)
def test_manual_order_between_entries_survives_a_forward_reference(
    tmp_path: Path, add: tuple[str, ...]
) -> None:
    inputs = _project_sources(
        tmp_path,
        add,
        {
            "top.sv": "module top; import words::*; word_t value; endmodule\n",
            "words.sv": "package words; typedef logic word_t; endpackage\n",
        },
    )
    assert [path.name for path in inputs.files] == ["top.sv", "words.sv"]
    with patch("pyslang.driver.Driver") as driver:
        assert sort_packages(inputs).files == inputs.files
        driver.assert_not_called()
