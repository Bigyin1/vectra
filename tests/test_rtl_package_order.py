"""Import-based ordering of compiled SystemVerilog packages."""

from pathlib import Path

import pytest
from vectra_rtl import SourceList, sort_packages, source_list
from vectra_rtl._internal.slang.pipeline import check_sources

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.rtl_helpers import set_options
from vectra.api.catalog import Catalog
from vectra.api.records import Ref
from vectra.testing.configuration import configured_home


def test_explicit_validation_of_sorted_list_distinguishes_omissions(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.consumer/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: ['*.sv*']}
  models: {add: [models]}
  filtered: {add: ['*.sv*', models], exclude: [models]}
targets:
  synth: {filesets: [rtl], tops: [top]}
  sim: {filesets: [rtl, models], tops: [top]}
  filtered: {filesets: [filtered], tops: [top]}
""",
            "top.sv": "module top; import words::*; word_t value; cell_model m(); endmodule\n",
            "words.svh": "package words; typedef int word_t; endpackage\n",
            "models/gate.sv": "module cell_model; endmodule\n",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    expected = (root / "words.svh", root / "top.sv")
    assert source_list(catalog, recipe, target="synth").files == expected
    assert source_list(catalog, recipe, target="sim").files == (*expected, root / "models/gate.sv")
    assert not caplog.messages

    filtered = source_list(catalog, recipe, target="filtered")
    assert filtered.files == expected
    assert "unknown module 'cell_model'" in check_sources(filtered).diagnostics[0]
    assert not check_sources(source_list(catalog, recipe, target="synth")).diagnostics


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("single_unit", [False, True])
def test_missing_module_preserves_all_selected_inputs(
    tmp_path: Path, enabled: bool, single_unit: bool
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.unresolved/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets: {rtl: {add: [.]}}
targets: {default: {filesets: [rtl], tops: [top]}}
""",
            "top.sv": "module top; import words::*; missing_cell inst(); endmodule\n",
            "unused.sv": "module unused; endmodule\n",
            "words.sv": "package words; endpackage\n",
        },
    )
    set_options(root, single_unit=single_unit, sort_packages=enabled)
    inputs = source_list(catalog, locked_recipe(catalog, path))
    assert inputs.single_unit is single_unit
    expected = ["top.sv", "unused.sv", "words.sv"]
    if enabled:
        expected.insert(0, expected.pop())
    assert [path.name for path in inputs.files] == expected
    report = check_sources(inputs)
    assert any("missing_cell" in item for item in report.order_errors)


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


def test_imports_inside_guards_and_compiled_headers(tmp_path: Path) -> None:
    paths = write_files(
        tmp_path,
        {
            "top.sv": 'module top; initial $display("package fake;"); endmodule\n',
            "consumer.svh": "`ifndef GUARD\npackage consumer;\n"
            "import a::X,\n b::*;\nendpackage\n`endif\n",
            "provider.vh": "package automatic b; import a::*; endpackage",
            "pair.sv": "package first; endpackage\npackage static a; import first::*; endpackage",
            "last.v": "module last; endmodule",
        },
    )
    ordered = sort_packages(SourceList(tuple(paths.values()), "sim"))
    assert [p.name for p in ordered.files] == [
        "pair.sv",
        "provider.vh",
        "consumer.svh",
        "top.sv",
        "last.v",
    ]
    assert ordered.package_files == ordered.files[:3]


def test_only_imports_create_edges(tmp_path: Path) -> None:
    paths = write_files(
        tmp_path,
        {
            "a.sv": "package a; /* import b::*; */ typedef b::t t; endpackage",
            "b.sv": "package b; typedef int t; endpackage",
            "unknown.sv": '`include "missing.svh"\nmodule top; endmodule',
        },
    )
    inputs = SourceList(tuple(paths.values()), "sim")
    ordered = sort_packages(inputs)
    assert ordered.files == inputs.files
    assert ordered.package_files == inputs.files[:2]


def test_ambiguous_group_does_not_block_independent_group(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from vectra_rtl._internal.model import SourceLayout, SourceOrderBlock

    paths = write_files(
        tmp_path,
        {
            "first.sv": "module first; endmodule",
            "duplicate1.sv": "package x; endpackage",
            "duplicate2.sv": "package x; endpackage",
            "ordinary.sv": "module ordinary; endmodule",
            "valid.sv": "package valid; endpackage",
        },
    )
    files = tuple(paths.values())
    groups = (SourceOrderBlock(files[:3], fileset="ambiguous"), SourceOrderBlock(files[3:]))
    result = sort_packages(SourceList(files, "sim", _layout=SourceLayout(groups=groups)))
    assert result.files == (*files[:3], files[-1], files[-2])
    assert "Duplicate package x" in caplog.text and "ambiguous" in caplog.text


def test_flow_without_optional_slang(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    import typer
    from typer.testing import CliRunner
    from vectra_rtl.cli import add_slang_command

    monkeypatch.setitem(sys.modules, "pyslang", None)
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\ntargets: {default: {filesets: [rtl]}}",
            "top.sv": "module top; missing u(); endmodule",
            "z.sv": "package z; endpackage",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    inputs = source_list(catalog, locked_recipe(catalog, path), "top")
    assert inputs.files == (root / "z.sv", root / "top.sv")

    app = typer.Typer()
    app.callback()(lambda: None)
    add_slang_command(app, catalog_factory=lambda _: catalog)
    runner = CliRunner()
    assert runner.invoke(app, ["slang", "--help"]).exit_code == 0
    result = runner.invoke(app, ["slang", "--recipe", str(path)])
    assert result.exit_code == 1 and "vectra-rtl[slang]" in result.stderr
