"""Exercise single-unit ordering on complete, generated hardware projects."""

from json import dumps
from pathlib import Path

import pytest

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.rtl import SourceList, source_list
from vectra.api.single_unit import narrow_single_unit, order_single_unit, validate_single_unit
from vectra.testing.configuration import configured_home

_BANKS = 4
_LANES = 12
_SPARES = 16
_CONFIG = "rtl/z_config.sv"
_WORDS = "rtl/y_words.sv"
_TOP = "rtl/a_fabric_top.sv"


@pytest.fixture(autouse=True)
def require_pyslang() -> None:
    pytest.importorskip("pyslang")


def _lane(name: str, offset: int) -> str:
    operator = "^" if name.startswith("fast_") else "+"
    return f"""\
module {name} #(parameter int Width = 8) (
    input logic clk,
    input logic [Width-1:0] data_in,
    output logic [Width-1:0] data_out
);
    always_ff @(posedge clk) data_out <= data_in {operator} Width'({offset});
endmodule
"""


def _lane_instances(bank: int, kind: str) -> str:
    return "\n".join(
        f"        {kind}_lane_{bank}_{lane} #(.Width(DATA_WIDTH)) u{lane} "
        f"(.clk(clk), .data_in(words[{lane}]), .data_out(words[{lane + 1}]));"
        for lane in range(_LANES)
    )


def _bank(bank: int) -> str:
    return f"""\
module bank_{bank} (
    input logic clk,
    input logic [fabric_config::DATA_WIDTH-1:0] data_in,
    output logic [fabric_config::DATA_WIDTH-1:0] data_out
);
    import fabric_config::*;
    import fabric_words::*;
    word_t words [0:{_LANES}];
    assign words[0] = data_in;
    if (FAST_ENABLED) begin : gen_fast
{_lane_instances(bank, "fast")}
    end else begin : gen_base
{_lane_instances(bank, "base")}
    end
    assign data_out = words[{_LANES}];
endmodule
"""


def _top() -> str:
    banks = "\n".join(
        f"    bank_{bank} u{bank} (.clk(clk), .data_in(words[{bank}]), "
        f".data_out(words[{bank + 1}]));"
        for bank in range(_BANKS)
    )
    return f"""\
module fabric_top (
    input logic clk,
    input logic [fabric_config::DATA_WIDTH-1:0] data_in,
    output logic [fabric_config::DATA_WIDTH-1:0] data_out
);
    import fabric_words::*;
    word_t words [0:{_BANKS}];
    assign words[0] = data_in;
{banks}
    assign data_out = words[{_BANKS}];
endmodule
"""


def _fabric(*, require_width_define: bool = False) -> dict[str, str]:
    width = "`FABRIC_WIDTH" if require_width_define else "8"
    files = {
        _CONFIG: f"""\
package fabric_config;
    localparam int DATA_WIDTH = {width};
`ifdef FAST_MODEL
    localparam bit FAST_ENABLED = 1;
`else
    localparam bit FAST_ENABLED = 0;
`endif
endpackage
""",
        _WORDS: """\
package fabric_words;
    import fabric_config::*;
    typedef logic [DATA_WIDTH-1:0] word_t;
endpackage
""",
        _TOP: _top(),
    }
    for bank in range(_BANKS):
        files[f"rtl/banks/bank_{bank}.sv"] = _bank(bank)
        for lane in range(_LANES):
            for kind in ("base", "fast"):
                name = f"{kind}_lane_{bank}_{lane}"
                files[f"rtl/lanes/{name}.sv"] = _lane(name, bank * _LANES + lane + 1)
    for spare in range(_SPARES):
        name = f"spare_lane_{spare}"
        files[f"rtl/spares/{name}.sv"] = _lane(name, spare + 1)
    return files


def _resolve(
    tmp_path: Path, files: dict[str, str], add: tuple[str, ...], target: str
) -> SourceList:
    project = tmp_path / "project"
    path = write_rtl_recipe(project, Ref("ip.fabric/1.0"))
    manifest = f"""\
filesets:
  rtl:
    add: {dumps(add)}
targets:
  synth: {{filesets: [rtl], tops: [fabric_top]}}
  fast: {{filesets: [rtl], tops: [fabric_top], defines: [FAST_MODEL]}}
"""
    write_files(project, {**files, "sources.yaml": manifest})
    catalog = Catalog(configured_home(tmp_path / "conan"))
    return source_list(catalog, locked_recipe(catalog, path), target=target, single_unit=True)


def _models(paths: tuple[Path, ...]) -> set[str]:
    return {path.stem for path in paths if path.parent.name in {"lanes", "spares"}}


def _expected_lanes(kind: str) -> set[str]:
    return {f"{kind}_lane_{bank}_{lane}" for bank in range(_BANKS) for lane in range(_LANES)}


@pytest.mark.parametrize(("target", "selected"), [("synth", "base"), ("fast", "fast")])
def test_order_and_narrow_generated_fabric(tmp_path: Path, target: str, selected: str) -> None:
    files = _fabric()
    sources = _resolve(tmp_path, files, ("rtl/**/*.sv",), target)
    assert len(sources.files) == len(files) == 119
    assert sources.files[0].name == "a_fabric_top.sv"
    assert tuple(path.name for path in sources.package_files) == ("y_words.sv", "z_config.sv")

    ordered = order_single_unit(sources)
    report = validate_single_unit(ordered)
    narrowed = narrow_single_unit(ordered)

    assert tuple(path.name for path in ordered.files[:3]) == (
        "z_config.sv",
        "y_words.sv",
        "a_fabric_top.sv",
    )
    assert report.diagnostics == ()
    assert _models(report.unused_files) == _models(sources.files) - _expected_lanes(selected)
    assert len(narrowed.files) == 55
    assert _models(narrowed.files) == _expected_lanes(selected)
    assert narrowed.package_files == ordered.package_files
    assert not validate_single_unit(narrowed).diagnostics


@pytest.mark.parametrize("authored", [True, False], ids=("hand-ordered", "ambiguous-glob"))
def test_fabric_prelude_respects_authored_macro_order(tmp_path: Path, *, authored: bool) -> None:
    enable = "configuration/z_enable.svh"
    select = "configuration/a_select.svh"
    width = "configuration/width.svh"
    files = {
        **_fabric(require_width_define=True),
        enable: "`define ENABLE_FAST\n",
        select: "`ifdef ENABLE_FAST\n`define FAST_MODEL\n`endif\n",
        width: "`define FABRIC_WIDTH 8\n",
    }
    add = (
        (enable, select, "rtl/**/*.sv", _CONFIG, "configuration/width*.svh")
        if authored
        else ("configuration/*.svh", "rtl/**/*.sv", _CONFIG)
    )
    sources = _resolve(tmp_path, files, add, "synth")

    if not authored:
        assert not validate_single_unit(sources).diagnostics
        with pytest.raises(InvalidPackage, match="Ambiguous single-unit order") as error:
            order_single_unit(sources)
        assert Path(select).name in str(error.value)
        return
    assert validate_single_unit(sources).diagnostics

    ordered = order_single_unit(sources)
    paths = [path.name for path in ordered.files]
    assert paths.index(Path(enable).name) < paths.index(Path(select).name)
    assert paths.index(Path(width).name) < paths.index(Path(_CONFIG).name)
    assert not validate_single_unit(ordered).diagnostics
    assert _models(narrow_single_unit(ordered).files) == _expected_lanes("fast")
