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
    assert not validate_single_unit(ordered).diagnostics


def test_order_ignores_package_import_in_inactive_branch(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("other.sv", "config_pkg.sv", "top.sv"),
        {
            "other.sv": "package other;\n`ifdef FEATURE\nimport config_pkg::*;\n"
            "`endif\nendpackage\n",
            "top.sv": "module top; endmodule\n",
            "config_pkg.sv": "package config_pkg; typedef logic word_t; endpackage\n",
        },
    )

    assert sort_packages(sources).files == sources.files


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


def test_order_reuses_explicit_library_units_and_their_headers(tmp_path: Path) -> None:
    from pyslang.driver import Driver

    from vectra._internal.rtl.single_unit.compiler import compile_sources
    from vectra._internal.rtl.single_unit.debug import include_events
    from vectra._internal.rtl.single_unit.snapshot import capture_single_unit

    files = write_files(
        tmp_path,
        {
            "top.sv": "module top; p::word_t a; wrapper u(); endmodule\n",
            "pkg.sv": "`define LOCAL_ONLY\npackage p; typedef logic word_t; endpackage\n",
            "lib.v": '`include "wrapper.vh"\n',
            "inc/wrapper.vh": '`include "leaf.vh"\nmodule wrapper; leaf i(); endmodule\n',
            "inc/leaf.vh": "`ifndef LOCAL_ONLY\nmodule leaf; endmodule\n`endif\n",
            "spare.v": "module spare; endmodule\n",
        },
    )
    inputs = SourceList(
        (files["top.sv"], files["pkg.sv"]),
        "sim",
        tops=("top",),
        incdirs=(tmp_path / "inc",),
        vlibs=(files["lib.v"], files["spare.v"]),
    )
    with patch("pyslang.driver.Driver", wraps=Driver) as driver:
        ordered = sort_packages(inputs)
    assert driver.call_count == 1
    assert ordered.files == inputs.files[::-1]
    initial = compile_sources(inputs)
    cached = compile_sources(ordered, initial)
    fresh = compile_sources(ordered)
    assert not cached.raw_errors
    assert not fresh.raw_errors
    assert capture_single_unit(cached) == capture_single_unit(fresh)
    assert list(include_events(cached)) == list(include_events(fresh))
    assert sort_packages(inputs, narrow=True).vlibs == (files["lib.v"],)


@pytest.mark.parametrize("with_explicit", [False, True])
def test_order_repeats_directory_lookup_with_cached_design_inputs(
    tmp_path: Path, *, with_explicit: bool
) -> None:
    from pyslang import SourceManager

    from vectra._internal.rtl.single_unit.compiler import compile_sources, error_change
    from vectra._internal.rtl.single_unit.snapshot import capture_single_unit

    files = write_files(
        tmp_path,
        {
            "top.sv": (
                "module top; localparam string SRC = `__FILE__;\n"
                "`ifdef ACTIVE\ncurrent c();\n`else\nold o();\n`endif\n"
                "always_used i(); endmodule\n"
            ),
            "pkg.sv": "`define ACTIVE\npackage p; endpackage\n",
            "rtl.sv": "module other; endmodule\n",
            "cells/current.sv": "module current; child u(); endmodule\n",
            "cells/old.v": "module old; endmodule\n",
            "cells/child.v": "module child; endmodule\n",
            "cells/always_used.v": "module always_used; endmodule\n",
            "unused/current.sv": "module current; typo u(); endmodule\n",
            "models.v": "module models; endmodule\n",
        },
    )
    libraries: tuple[Path, ...] = (tmp_path / "cells", tmp_path / "unused")
    if with_explicit:
        libraries = (files["models.v"], *libraries)
    inputs = SourceList(
        (files["top.sv"], files["pkg.sv"], files["rtl.sv"]),
        "sim",
        tops=("top",),
        vlibs=libraries,
    )
    original = compile_sources(inputs)
    assert files["cells/old.v"] in capture_single_unit(original).loaded
    ordered = sort_packages(inputs)
    assert ordered.files[0] == files["pkg.sv"]
    assigned = set()
    assign = SourceManager.assignText

    def record(manager: SourceManager, path: str, text: str) -> object:
        assigned.add(Path(path))
        return assign(manager, path, text)

    with patch.object(SourceManager, "assignText", record):
        cached = compile_sources(ordered, original)
    assert assigned == set(inputs.files) | ({files["models.v"]} if with_explicit else set())
    fresh = compile_sources(ordered)
    assert not cached.raw_errors
    assert error_change(fresh, cached) is None
    snapshot = capture_single_unit(cached)
    assert snapshot == capture_single_unit(fresh)
    assert files["cells/old.v"] not in snapshot.loaded
    assert files["cells/child.v"] in snapshot.loaded
    assert files["cells/always_used.v"] in snapshot.loaded


def test_directory_reparse_preserves_errors_and_non_utf8_comments(tmp_path: Path) -> None:
    from vectra._internal.rtl.single_unit.compiler import compile_sources, error_change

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
    cached = compile_sources(ordered, compile_sources(inputs))
    assert cached.missing == {"missing"}
    assert error_change(cached, compile_sources(ordered)) is None
    assert sort_packages(inputs, narrow=True).files == (files["pkg.sv"], files["top.sv"])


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
        "z_pkg.svh",
        "defines.svh",
        "leaf.sv",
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
    assert not validate_single_unit(ordered).diagnostics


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
            "logic/types/z.sv": "package ports; typedef words::word_t port_t; endpackage\n",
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
    assert not validate_single_unit(ordered).diagnostics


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
    assert "before its declaration" in validate_single_unit(inputs).order_errors[0]
