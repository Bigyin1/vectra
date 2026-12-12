"""Order single-unit RTL files using PySlang and source-list intent."""

from json import dumps
from pathlib import Path

import pytest

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.rtl_corpus.projects import resolve
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.rtl import SourceList, source_list
from vectra.api.single_unit import narrow_single_unit, order_single_unit, validate_single_unit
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


@pytest.mark.parametrize(
    ("add", "extension"),
    [(("*.sv",), "sv"), (("*.sv*",), "svh")],
    ids=("source-glob", "header-glob"),
)
def test_order_repairs_unique_macro_definition(
    tmp_path: Path, add: tuple[str, ...], extension: str
) -> None:
    consumer = f"a_consumer.{extension}"
    provider = f"z_defines.{extension}"
    sources = _project_sources(
        tmp_path,
        add,
        {
            consumer: "localparam int WIDTH = `BUILD_WIDTH;\n",
            provider: "`define BUILD_WIDTH 4\n",
            "top.sv": "module top; logic [WIDTH-1:0] data; endmodule\n",
        },
    )

    assert sources.files.index(tmp_path / "project" / consumer) < sources.files.index(
        tmp_path / "project" / provider
    )
    assert validate_single_unit(sources).diagnostics

    ordered = order_single_unit(sources)

    assert tuple(path.name for path in ordered.files) == (provider, consumer, "top.sv")
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize("glob_first", [False, True], ids=("literal", "glob-then-literal"))
@pytest.mark.parametrize(
    ("provider", "consumer", "name"),
    [
        (
            "`define REQUIRED_WIDTH 4\n",
            "module top; logic [`REQUIRED_WIDTH-1:0] data; endmodule\n",
            "REQUIRED_WIDTH",
        ),
        (
            "package config_pkg; typedef logic word_t; endpackage\n",
            "module top; import config_pkg::*; word_t data; endmodule\n",
            "config_pkg",
        ),
    ],
    ids=("required-macro", "active-package-import"),
)
def test_order_reports_conflicts_with_literal_precedence(
    tmp_path: Path, provider: str, consumer: str, name: str, *, glob_first: bool
) -> None:
    provider_file = "a_provider.sv"
    consumer_file = "z_top.sv"
    literal = (consumer_file, provider_file)
    sources = _project_sources(
        tmp_path,
        ("*.sv", *literal) if glob_first else literal,
        {provider_file: provider, consumer_file: consumer},
    )
    if glob_first:
        assert tuple(path.name for path in sources.files) == (provider_file, consumer_file)
        assert not validate_single_unit(sources).diagnostics

    with pytest.raises(InvalidPackage) as error:
        order_single_unit(sources)

    detail = str(error.value)
    assert all(value in detail for value in (provider_file, consumer_file, name))
    assert any(value in detail.lower() for value in ("explicit", "literal", "declared"))


@pytest.mark.parametrize("entry", ["rtl", "rtl/*.sv"], ids=("directory", "glob"))
def test_order_can_repair_precedence_of_enumerated_files(tmp_path: Path, entry: str) -> None:
    sources = _project_sources(
        tmp_path,
        (entry,),
        {
            "rtl/a_top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "rtl/z_width.sv": "`define WIDTH 4\n",
        },
    )
    assert tuple(path.name for path in sources.files) == ("a_top.sv", "z_width.sv")

    ordered = order_single_unit(sources)

    assert tuple(path.name for path in ordered.files) == ("z_width.sv", "a_top.sv")
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize("pattern", ["rtl/[w]idth.sv", "rtl/width*.sv"])
def test_single_glob_match_can_move_across_literal_paths(tmp_path: Path, pattern: str) -> None:
    sources = _project_sources(
        tmp_path,
        ("top.sv", pattern, "monitor.sv"),
        {
            "top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "rtl/width.sv": "`define WIDTH 4\n",
            "rtl/xidth.sv": "module xidth; endmodule\n",
            "monitor.sv": "module monitor; endmodule\n",
        },
    )
    top, width, monitor = sources.files
    assert (top.name, width.name, monitor.name) == ("top.sv", "width.sv", "monitor.sv")
    assert sources._order[0].explicit == (top, monitor)

    ordered = order_single_unit(sources)

    assert ordered.files == (width, top, monitor)
    assert not validate_single_unit(ordered).diagnostics


def test_order_applies_literal_order_before_header_discovery(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv", "z_mode.sv", "a_top.sv"),
        {
            "a_top.sv": (
                "module top;\n`ifndef MODE\nlogic [`OPTIONAL-1:0] data;\n`endif\nendmodule\n"
            ),
            "z_mode.sv": "`define MODE\n",
            "x/optional.svh": "`define OPTIONAL 4\n",
            "y/optional.svh": "`define OPTIONAL 8\n",
        },
    )
    assert validate_single_unit(sources).diagnostics

    ordered = order_single_unit(sources)

    assert tuple(path.name for path in ordered.files) == ("z_mode.sv", "a_top.sv")
    assert not validate_single_unit(ordered).diagnostics


def test_order_does_not_move_literals_across_discovered_compiler_directive(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv", "z_defs.sv", "a_top.sv"),
        {
            "a_top.sv": "module top; endmodule\n",
            "m_settings.sv": "`default_nettype none\n",
            "z_defs.sv": "module spare; endmodule\n",
        },
    )
    assert not validate_single_unit(sources).diagnostics

    with pytest.raises(InvalidPackage, match="compiler directive"):
        order_single_unit(sources)


def test_order_follows_macro_errors_through_an_include(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv*",),
        {
            "top.sv": 'module top;\n`include "width.svh"\nendmodule\n',
            "include/width.svh": "logic [`WIDTH-1:0] data;\n",
            "z_wrap.svh": "`define WIDTH `BASE_WIDTH\n",
            "y_base.svh": "`define BASE_WIDTH 4\n",
        },
        incdirs=("include",),
    )
    assert validate_single_unit(sources).diagnostics

    ordered = order_single_unit(sources)

    assert ordered.files[-1].name == "top.sv"
    assert {path.name for path in ordered.files[:-1]} == {"z_wrap.svh", "y_base.svh"}
    assert ordered.incdirs == sources.incdirs
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize("extension", ["svh", "vh"])
def test_order_discovers_include_only_headers_omitted_from_add(
    tmp_path: Path, extension: str
) -> None:
    header = f"width.{extension}"
    sources = _project_sources(
        tmp_path,
        ("**/*.sv",),
        {
            "rtl/a_top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "rtl/z_provider.sv": f'`include "{header}"\nmodule provider; endmodule\n',
            f"include/parts/{header}": "`define WIDTH 4\n",
            "include/unused/unneeded.vh": "`define UNUSED 1\n",
        },
    )
    root = tmp_path / "project"
    top = root / "rtl/a_top.sv"
    provider = root / "rtl/z_provider.sv"
    assert sources.files == (top, provider)
    assert sources.incdirs == ()
    assert validate_single_unit(sources).diagnostics

    ordered = order_single_unit(sources)

    assert ordered.files == (provider, top)
    assert root / "include/parts" in ordered.incdirs
    assert not validate_single_unit(ordered).diagnostics


def test_order_honors_explicit_empty_include_search(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("**/*.sv",),
        {
            "rtl/top.sv": 'module top;\n`include "field.svh"\nendmodule\n',
            "include/field.svh": "logic marker;\n",
        },
        incdirs=(),
    )
    assert sources.incdirs == ()

    with pytest.raises(InvalidPackage, match=r"field\.svh"):
        order_single_unit(sources)


def test_order_promotes_unlisted_header_with_required_macro(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("**/*.sv",),
        {
            "rtl/top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "prelude/z_defs.svh": "`define WIDTH 4\n",
            "prelude/unused.svh": "`define UNUSED 1\n",
        },
    )
    root = tmp_path / "project"
    top = root / "rtl/top.sv"
    definitions = root / "prelude/z_defs.svh"
    assert sources.files == (top,)
    assert sources.incdirs == ()
    assert validate_single_unit(sources).diagnostics

    ordered = order_single_unit(sources)

    assert ordered.files == (definitions, top)
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize("scope_only", [False, True], ids=("import", "scoped-name"))
def test_order_discovers_unlisted_packages_in_selected_tree(
    tmp_path: Path, *, scope_only: bool
) -> None:
    usage = "result_pkg::word_t data;" if scope_only else "import result_pkg::*; word_t data;"
    sources = _project_sources(
        tmp_path,
        ("rtl",),
        {
            "rtl/top.sv": f"module top; {usage} endmodule\n",
            "rtl/include/result.svh": (
                "package result_pkg; import base_pkg::*; typedef base_word_t word_t; endpackage\n"
            ),
            "rtl/include/base.svh": (
                "`ifndef BASE_SVH\n`define BASE_SVH\n"
                "package base_pkg; typedef logic base_word_t; endpackage\n`endif\n"
            ),
            "rtl/include/unneeded.svh": "package unused_pkg; endpackage\n",
        },
    )
    assert tuple(path.name for path in sources.files) == ("top.sv",)

    ordered = order_single_unit(sources)

    assert tuple(path.name for path in ordered.files) == ("base.svh", "result.svh", "top.sv")
    assert tuple(path.name for path in ordered.package_files) == ("base.svh", "result.svh")
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize("depth", (4, 5), ids=("fits-budget", "exceeds-budget"))
def test_order_checks_newly_discovered_package_chains_within_trial_budget(
    tmp_path: Path, depth: int
) -> None:
    sources = resolve(tmp_path, "trial-limit", "headers", size=depth)

    if depth == 5:
        with pytest.raises(InvalidPackage, match=r"unknown package 'step_4'") as error:
            order_single_unit(sources)
        assert "limit of 4 trials" in str(error.value)
        assert "adding standalone headers" in str(error.value)
    else:
        ordered = order_single_unit(sources)
        expected = tuple(f"step_{index}.svh" for index in reversed(range(depth)))
        assert tuple(path.name for path in ordered.files) == (*expected, "top.sv")
        assert not validate_single_unit(ordered).diagnostics


def test_order_reports_conflicting_unlisted_package_headers(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("rtl",),
        {
            "rtl/top.sv": "module top; import chosen_pkg::*; endmodule\n",
            "rtl/one.svh": "package chosen_pkg; endpackage\n",
            "rtl/two.svh": "package chosen_pkg; endpackage\n",
        },
    )

    with pytest.raises(InvalidPackage, match="standalone header for package chosen_pkg") as error:
        order_single_unit(sources)

    assert all(name in str(error.value) for name in ("one.svh", "two.svh"))


def test_order_does_not_promote_ambiguous_unlisted_headers(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("**/*.sv",),
        {
            "rtl/top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "prelude/width.svh": "`define WIDTH 4\n",
            "alternatives/width.svh": "`define WIDTH 8\n",
        },
    )

    with pytest.raises(InvalidPackage, match="WIDTH"):
        order_single_unit(sources)


@pytest.mark.parametrize("header_entry", ["prelude/*.svh", "prelude/width.svh"])
def test_order_keeps_selected_standalone_header_with_discovered_include(
    tmp_path: Path, header_entry: str
) -> None:
    sources = _project_sources(
        tmp_path,
        ("**/*.sv", header_entry),
        {
            "rtl/top.sv": (
                'module top;\n`include "field.vh"\nlogic [`WIDTH-1:0] data;\nendmodule\n'
            ),
            "include/required/field.vh": "logic marker;\n",
            "prelude/width.svh": "`define WIDTH 4\n",
        },
    )
    root = tmp_path / "project"
    top = root / "rtl/top.sv"
    header = root / "prelude/width.svh"
    assert sources.files == (top, header)
    assert sources.incdirs == ()

    ordered = order_single_unit(sources)

    assert ordered.files == (header, top)
    assert root / "include/required" in ordered.incdirs
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize(
    ("consumer", "provider"),
    [("a_top.sv", "b_provider.sv"), ("b_top.sv", "a_provider.sv")],
    ids=("consumer-first", "provider-first"),
)
def test_order_drops_globbed_header_owned_by_textual_include(
    tmp_path: Path, consumer: str, provider: str
) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv*",),
        {
            consumer: "module top; logic [`WIDTH-1:0] data; endmodule\n",
            provider: '`include "width.svh"\nmodule provider; endmodule\n',
            "width.svh": "`define WIDTH 4\n",
        },
    )
    assert tuple(path.name for path in sources.files) == (
        *sorted((consumer, provider)),
        "width.svh",
    )

    ordered = order_single_unit(sources)

    assert tuple(path.name for path in ordered.files) == (provider, consumer)
    assert not validate_single_unit(ordered).diagnostics


def test_order_infers_guarded_include_only_role_even_when_header_comes_first(
    tmp_path: Path,
) -> None:
    sources = _project_sources(
        tmp_path,
        ("**/*.sv*",),
        {
            "rtl/a_width.svh": (
                "`ifndef WIDTH_HEADER\n`define WIDTH_HEADER\n`define WIDTH 4\n`endif\n"
            ),
            "rtl/b_top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "rtl/provider.sv": '`include "a_width.svh"\nmodule provider; endmodule\n',
        },
    )
    assert sources.files[0].name == "a_width.svh"
    assert not validate_single_unit(sources).diagnostics

    ordered = order_single_unit(sources)

    assert tuple(path.name for path in ordered.files) == ("provider.sv", "b_top.sv")
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize("same_file", [False, True])
def test_macro_repair_cannot_hide_a_branch_change_after_header_removal(
    tmp_path: Path, *, same_file: bool
) -> None:
    width = "logic [`WIDTH-1:0] data;"
    files = {
        "first.svh": "`ifndef FIRST_H\n`define FIRST_H\n`define TRACE\n`endif\n",
        "z_size.sv": "`define WIDTH 4\n",
        "top.sv": "module top;\n`ifdef TRACE\nlogic enabled;\n`endif\n"
        '`include "first.svh"\n' + (width if same_file else "") + "\nendmodule\n",
    }
    if not same_file:
        files["leaf.sv"] = f"module leaf; {width} endmodule\n"
    sources = _project_sources(tmp_path, ("*.sv*",), files)
    with pytest.raises(InvalidPackage, match=r"changes active syntax in .*top\.sv"):
        order_single_unit(sources)


@pytest.mark.parametrize(
    ("entry", "packages_only"), [("*.sv", False), ("*.sv*", False), ("*.sv*", True)]
)
def test_competing_timescales_require_explicit_order(
    tmp_path: Path, entry: str, *, packages_only: bool
) -> None:
    files = {
        "a.svh": "`timescale 1ns/1ps\n`define WIDTH 3\n",
        "b.svh": "`timescale 1ps/1ps\n`define DEPTH 12\n",
        "top.sv": "module top; logic [`WIDTH:0] x; logic [`DEPTH:0] y; "
        "localparam time DELAY = 1ns; endmodule\n",
    }
    inputs = _project_sources(tmp_path / "auto", (entry,), files)
    with pytest.raises(InvalidPackage, match="compiler directive") as caught:
        order_single_unit(inputs, packages_only=packages_only)
    assert all(term in str(caught.value) for term in ("a.svh", "b.svh", "explicitly"))
    manual = _project_sources(tmp_path / "manual", ("b.svh", "a.svh", "*.sv"), files)
    assert order_single_unit(manual, packages_only=packages_only).files == manual.files


def test_order_retains_header_with_no_active_include(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("**/*",),
        {
            "a_top.sv": (
                "module top;\n"
                '`ifdef ALTERNATE\n`include "z_width.vh"\n`endif\n'
                '`include "inside.svh"\n'
                "logic [`WIDTH-1:0] data;\nendmodule\n"
            ),
            "inside.svh": "assign unused = 1'b0;\n",
            "z_width.vh": "`define WIDTH 4\n",
        },
    )
    assert validate_single_unit(sources).diagnostics

    ordered = order_single_unit(sources)

    assert tuple(path.name for path in ordered.files) == ("z_width.vh", "a_top.sv")
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize("textual_include", [True, False], ids=("include", "standalone"))
def test_order_discovery_keeps_header_only_components(
    tmp_path: Path, *, textual_include: bool
) -> None:
    from dataclasses import replace

    library = _project_sources(
        tmp_path / "library",
        ("include",),
        {"include/defs.svh": "`define WIDTH 4\n"},
        tops=(),
    )
    include = '`include "defs.svh"\n' if textual_include else ""
    top = _project_sources(
        tmp_path / "top",
        ("rtl/*.sv",),
        {"rtl/top.sv": f"{include}module top; logic [`WIDTH-1:0] data; endmodule\n"},
        incdirs=(),
    )
    (library_block,) = library._order
    sources = replace(top, _order=(replace(library_block, dependency=True), *top._order))
    assert sources.incdirs == ()
    assert not library.files
    ordered = order_single_unit(sources)
    expected = () if textual_include else (tmp_path / "library/project/include/defs.svh",)
    assert ordered.files == (*expected, *sources.files)
    assert (tmp_path / "library/project/include") in ordered.incdirs
    assert not validate_single_unit(ordered).diagnostics


def test_single_unit_resolution_reports_missing_tops_with_header_search(tmp_path: Path) -> None:
    with pytest.raises(InvalidPackage, match="No RTL declarations for 'missing'"):
        _project_sources(
            tmp_path,
            ("rtl/*.sv",),
            {
                "rtl/top.sv": "module top; endmodule\n",
                "include/unused.svh": "module missing; endmodule\n",
            },
            tops=("missing",),
        )


def test_order_finds_top_in_an_automatically_included_header(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("rtl/*.sv",),
        {
            "rtl/wrapper.sv": '`include "design.svh"\n',
            "include/rtl/design.svh": "module top; endmodule\n",
        },
    )
    assert sources.incdirs == ()

    ordered = order_single_unit(sources)

    assert ordered.files == sources.files
    assert (tmp_path / "project/include/rtl") in ordered.incdirs
    assert not validate_single_unit(ordered).diagnostics


def test_order_keeps_globbed_standalone_header(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv*",),
        {
            "a_top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "z_width.svh": "`define WIDTH 4\n",
        },
    )
    assert tuple(path.name for path in sources.files) == ("a_top.sv", "z_width.svh")

    ordered = order_single_unit(sources)

    assert tuple(path.name for path in ordered.files) == ("z_width.svh", "a_top.sv")
    assert not validate_single_unit(ordered).diagnostics


def test_order_keeps_explicit_header_even_when_included(tmp_path: Path) -> None:
    authored_order = ("width.svh", "provider.sv", "top.sv")
    sources = _project_sources(
        tmp_path,
        authored_order,
        {
            "width.svh": "`ifndef WIDTH_HEADER\n`define WIDTH_HEADER\n`define WIDTH 4\n`endif\n",
            "provider.sv": '`include "width.svh"\nmodule provider; endmodule\n',
            "top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
        },
    )

    ordered = order_single_unit(sources)

    assert tuple(path.name for path in ordered.files) == authored_order
    assert not validate_single_unit(ordered).diagnostics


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

    ordered = order_single_unit(sources)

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

    assert order_single_unit(sources) == sources


@pytest.mark.parametrize("literal", [True, False], ids=("literal", "glob"))
def test_order_requires_intent_for_conditional_macro_semantics(
    tmp_path: Path, *, literal: bool
) -> None:
    sources = _project_sources(
        tmp_path,
        ("top.sv", "feature.sv") if literal else ("*.sv",),
        {
            "feature.sv": "`define FEATURE\n",
            "top.sv": """\
module top(output logic out);
`ifdef FEATURE
  assign out = 1'b1;
`else
  assign out = 1'b0;
`endif
endmodule
""",
        },
    )
    assert not validate_single_unit(sources).diagnostics
    if literal:
        assert order_single_unit(sources) == sources
        return

    with pytest.raises(InvalidPackage) as error:
        order_single_unit(sources)
    assert all(name in str(error.value) for name in ("FEATURE", "feature.sv", "top.sv"))


def test_order_accepts_an_already_ordered_required_macro_from_glob(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv",),
        {
            "a_defines.sv": "`define WIDTH 4\n",
            "top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
        },
    )

    assert order_single_unit(sources) == sources


def test_order_preserves_ambiguity_when_initial_define_can_satisfy_read(tmp_path: Path) -> None:
    from dataclasses import replace

    sources = _project_sources(
        tmp_path,
        ("*.sv",),
        {
            "a_defines.sv": "`define WIDTH 4\n",
            "top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
        },
    )
    configured = replace(sources, defines=("WIDTH=8",))

    with pytest.raises(InvalidPackage, match="Ambiguous single-unit order for macro WIDTH"):
        order_single_unit(configured)


def test_order_repairs_a_macro_chain_discovered_by_glob(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv",),
        {
            "a_top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "b_wrap.sv": "`define WIDTH `BASE_WIDTH\n",
            "c_base.sv": "`define BASE_WIDTH 4\n",
        },
    )
    ordered = order_single_unit(sources)

    assert ordered.files[-1].name == "a_top.sv"
    assert not validate_single_unit(ordered).diagnostics


def test_order_repairs_macro_alias_for_all_discovered_consumers(tmp_path: Path) -> None:
    sources = resolve(tmp_path, "fanout", "alias", size=24)
    assert len(sources.files) == 27
    ordered = order_single_unit(sources)

    assert {path.name for path in ordered.files[1:3]} == {"z_wrap.sv", "zz_base.sv"}
    assert not validate_single_unit(ordered).diagnostics


def test_order_uses_literal_macro_order_after_glob_deduplication(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv", "top.sv", "feature.sv"),
        {
            "feature.sv": "`define FEATURE\n",
            "top.sv": "module top;\n`ifdef FEATURE\nlogic enabled;\n`endif\nendmodule\n",
        },
    )

    assert sources.files[0].name == "feature.sv"
    ordered = order_single_unit(sources)

    assert tuple(path.name for path in ordered.files) == ("top.sv", "feature.sv")
    assert not validate_single_unit(ordered).diagnostics


def test_order_does_not_treat_a_directive_barrier_as_authored_intent(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("*.sv",),
        {
            "top.sv": "module top;\n`ifdef FEATURE\nlogic enabled;\n`endif\nendmodule\n",
            "z_feature.sv": "`default_nettype none\n`define FEATURE\n",
        },
    )

    with pytest.raises(InvalidPackage, match="Ambiguous single-unit order for macro FEATURE"):
        order_single_unit(sources)


@pytest.mark.parametrize(
    ("prelude", "symbols"),
    [
        ('\x60define HEADER "feature.svh"\n\x60include \x60HEADER\n', ""),
        ("\x60define ENABLE \x60define FEATURE\n\x60ENABLE\n", ""),
        ("\x60undefineall\n", "\x60define FEATURE\n"),
    ],
    ids=("computed-include", "macro-generates-directive", "undefineall"),
)
def test_order_requires_explicit_dynamic_directive_order(
    tmp_path: Path, prelude: str, symbols: str
) -> None:
    files = {
        "symbols.sv": symbols,
        "prelude.sv": prelude,
        "feature.svh": "\x60define FEATURE\n",
        "top.sv": (
            "module top(output logic out);\n"
            "\x60ifdef FEATURE\nassign out = 1;\n\x60else\nassign out = 0;\n\x60endif\nendmodule\n"
        ),
    }
    sources = _project_sources(tmp_path / "glob", ("symbols.sv", "*.sv", "top.sv"), files)
    explicit = _project_sources(tmp_path / "literal", ("symbols.sv", "prelude.sv", "top.sv"), files)

    assert not validate_single_unit(sources).diagnostics
    assert order_single_unit(explicit).files == explicit.files
    with pytest.raises(InvalidPackage, match="Ambiguous single-unit order for macro FEATURE"):
        order_single_unit(sources)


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

    with pytest.raises(InvalidPackage, match=r"Ambiguous single-unit order for macro FEATURE"):
        order_single_unit(sources)


def test_order_reports_conflicting_macro_providers(tmp_path: Path) -> None:
    files = write_files(
        tmp_path,
        {
            "top.sv": "module top; logic [`WIDTH-1:0] data; endmodule\n",
            "first.svh": "`define WIDTH 4\n",
            "second.svh": "`define WIDTH 8\n",
        },
    )
    with pytest.raises(InvalidPackage) as error:
        order_single_unit(SourceList(tuple(files.values()), "synth", tops=("top",)))

    assert all(name in str(error.value) for name in ("WIDTH", "first.svh", "second.svh"))


def test_order_reports_conflict_with_explicit_conditional_order(tmp_path: Path) -> None:
    sources = _project_sources(
        tmp_path,
        ("top.sv", "config_pkg.sv"),
        {
            "top.sv": "\n".join(
                ("`define NARROW", "module top; import config_pkg::*; word_t value; endmodule", "")
            ),
            "config_pkg.sv": """\
package config_pkg;
`ifdef NARROW
  typedef logic [3:0] word_t;
`else
  typedef logic [7:0] word_t;
`endif
endpackage
""",
        },
    )
    assert not validate_single_unit(sources).diagnostics

    with pytest.raises(InvalidPackage) as error:
        order_single_unit(sources)
    assert all(name in str(error.value) for name in ("explicit order", "top.sv", "config_pkg.sv"))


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

    ordered = order_single_unit(sources)

    assert ordered == sources
    assert not validate_single_unit(ordered).diagnostics
    narrowed = narrow_single_unit(ordered)
    assert narrowed.files == (files["top.sv"], files["cell_model.sv"])
    assert narrowed.tops == sources.tops
    assert narrowed.defines == sources.defines


def test_order_respects_authored_dependency_order_and_resolves_headers(tmp_path: Path) -> None:
    from vectra.api.rtl import SourceOrderBlock

    files = write_files(
        tmp_path,
        {
            "dep/first.sv": '`include "defs.svh"\nmodule first; endmodule\n',
            "dep/defs.svh": "`ifndef GUARD\n`define GUARD\n`define LIB_WIDTH 8\n`endif\n",
            "dep/second.sv": "module second; endmodule\n",
            "root/top.sv": (
                "module top; first a(); second b(); logic [`WIDTH-1:0] data; endmodule\n"
            ),
            "root/width.sv": "`define WIDTH 4\n",
        },
    )
    dependency = (files["dep/first.sv"], files["dep/defs.svh"], files["dep/second.sv"])
    root = (files["root/top.sv"], files["root/width.sv"])
    sources = SourceList(
        (*dependency, *root),
        "synth",
        tops=("top",),
        _order=(
            SourceOrderBlock(dependency, (dependency[-1], dependency[0]), dependency=True),
            SourceOrderBlock(root, ()),
        ),
    )

    ordered = order_single_unit(sources)

    assert ordered.files == (dependency[-1], dependency[0], *root[::-1])
    assert not validate_single_unit(ordered).diagnostics


def test_order_repairs_dependency_macros_without_crossing_component_boundaries(
    tmp_path: Path,
) -> None:
    from vectra.api.rtl import SourceOrderBlock

    files = write_files(
        tmp_path,
        {
            "dep/leaf.sv": "module leaf; logic [`WIDTH-1:0] data; endmodule\n",
            "dep/width.sv": "`define WIDTH 4\n",
            "root/top.sv": "module top; leaf instance_0(); endmodule\n",
        },
    )
    dependency = (files["dep/leaf.sv"], files["dep/width.sv"])
    root = (files["root/top.sv"],)
    sources = SourceList(
        (*dependency, *root),
        "synth",
        tops=("top",),
        _order=(SourceOrderBlock(dependency, (), dependency=True), SourceOrderBlock(root, root)),
    )

    assert order_single_unit(sources).files == (*dependency[::-1], *root)
    invalid = SourceList(
        sources.files,
        "synth",
        tops=("top",),
        _order=(
            SourceOrderBlock(dependency[:1], (), dependency=True),
            SourceOrderBlock(dependency[1:], (), dependency=True),
            SourceOrderBlock(root, root),
        ),
    )
    with pytest.raises(InvalidPackage, match="component boundary") as error:
        order_single_unit(invalid)
    assert all(value in str(error.value) for value in ("leaf.sv", "width.sv", "WIDTH"))
