"""Raw Slang inventory keeps only possible effects and tracks their source owners."""

from pathlib import Path

import pytest

from vectra._internal.rtl.single_unit.macros import MacroLocation, MacroWrite, scan_macros
from vectra.api.rtl import SourceList


@pytest.fixture(autouse=True)
def require_pyslang() -> None:
    pytest.importorskip("pyslang")


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    return path


def test_native_inventory_follows_macro_bodies_to_the_call_site(tmp_path: Path) -> None:
    definitions = _write(
        tmp_path,
        "definitions.sv",
        '// `define FAKE 1\n`define WIDTH `BITS \\\n    + `EXTRA\nstring s = "`literal";',
    )
    consumer = _write(tmp_path, "top.sv", "module top; int x = `WIDTH; endmodule")
    result = scan_macros(SourceList((definitions, consumer), "default"))

    assert result.writes == {
        "WIDTH": (MacroWrite(MacroLocation(definitions, definitions, 2), True, True),)
    }
    location = MacroLocation(consumer, consumer, 1)
    assert result.reads == {
        "WIDTH": (MacroLocation(consumer, consumer, 1, required=True),),
        "BITS": (location,),
        "EXTRA": (location,),
    }


def test_includes_have_ordered_lookup_and_their_owning_source(tmp_path: Path) -> None:
    local = _write(
        tmp_path,
        "scope/inner.svh",
        "`ifndef INNER_SVH\n`define INNER_SVH\n`define LOCAL_VALUE 1\n`endif",
    )
    _write(tmp_path, "inc/inner.svh", "`define SHADOW_VALUE 2")
    outer = _write(tmp_path, "scope/outer.svh", '`include "inner.svh"')
    first = _write(tmp_path, "first.sv", '`include "outer.svh"')
    second = _write(tmp_path, "second.sv", '`include "outer.svh"')
    result = scan_macros(
        SourceList((first, second), "default", incdirs=(outer.parent, tmp_path / "inc"))
    )

    assert result.reads == {}
    assert result.writes == {
        "LOCAL_VALUE": (
            MacroWrite(MacroLocation(first, local, 3), False, True),
            MacroWrite(MacroLocation(second, local, 3), False, True),
        )
    }
    assert not result.barriers


def test_inactive_branches_are_skipped_only_when_fixed(tmp_path: Path) -> None:
    settings = _write(
        tmp_path,
        "settings.sv",
        """`ifdef FIXED
`define SELECTED 1
`else
`define DISABLED 2
`endif
`ifdef MAY_CHANGE
`define OPTION_A 1
`elsif UNKNOWN
`define OPTION_B 2
`else
`define OPTION_C 3
`endif""",
    )
    variable = _write(tmp_path, "variable.sv", "`define MAY_CHANGE")
    result = scan_macros(SourceList((settings, variable), "default", defines=("FIXED=4",)))

    assert set(result.writes) == {"SELECTED", "MAY_CHANGE", "OPTION_A", "OPTION_C"}
    assert result.writes["MAY_CHANGE"][0].unconditional
    assert not result.writes["OPTION_A"][0].unconditional
    assert result.reads["MAY_CHANGE"] == (MacroLocation(settings, settings, 6, True),)


def test_opaque_includes_and_stateful_directives_mark_barriers(tmp_path: Path) -> None:
    opaque = _write(tmp_path, "opaque.sv", "`include `HEADER")
    stateful = _write(tmp_path, "stateful.sv", "`default_nettype none")
    unset = _write(tmp_path, "unset.sv", "`undefineall")
    harmless = _write(tmp_path, "harmless.sv", "`undef REMOVED")
    result = scan_macros(SourceList((opaque, stateful, unset, harmless), "default"))

    assert result.barriers == {opaque, stateful, unset}
    assert result.unknown_effects == (
        MacroLocation(opaque, opaque, 1),
        MacroLocation(unset, unset, 1),
    )
    assert result.reads["HEADER"] == (MacroLocation(opaque, opaque, 1, required=True),)
    assert result.writes["REMOVED"] == (
        MacroWrite(MacroLocation(harmless, harmless, 1), True, False),
    )


def test_only_reads_outside_conditional_blocks_are_required(tmp_path: Path) -> None:
    header = _write(tmp_path, "body.svh", "logic [`WIDTH-1:0] data;")
    root = _write(
        tmp_path,
        "top.sv",
        '`include "body.svh"\n`ifdef ENABLED\nlogic [`WIDTH-1:0] optional;\n`endif',
    )
    result = scan_macros(SourceList((root,), "default", defines=("ENABLED",)))

    assert result.reads["WIDTH"] == (
        MacroLocation(root, header, 1, required=True),
        MacroLocation(root, root, 3),
    )
    assert result.reads["ENABLED"] == (MacroLocation(root, root, 2, conditional=True),)
