"""Elaborate generated hardware designs with single-unit file ordering."""

from __future__ import annotations

from pathlib import Path
from shutil import which
from subprocess import run

import pytest

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.records import Ref
from vectra.api.rtl import SourceList, source_list
from vectra.api.single_unit import narrow_single_unit, order_single_unit, validate_single_unit
from vectra.testing.configuration import configured_home

pytestmark = pytest.mark.rtl_corpus

_CHANNELS = 12
_STAGES = 8
_SPARE_MODELS = 72

_MANIFEST = """\
filesets:
  rtl:
    add: [rtl/unit_constants.sv, rtl/design/*.sv, rtl/stages, rtl/channels, rtl/config/*.svh]
    incdirs: [rtl/include]
  models:
    add: [models/technology, models/stdlib]
  calibration:
    add: [rtl/calibration.sv]
targets:
  capture:
    filesets: [rtl, models]
    tops: [acquisition_top]
    defines: [BUILD_SAMPLE_BITS=12, BUILD_NOISE_FLOOR=5]
  calibrated:
    filesets: [rtl, calibration, models]
    tops: [acquisition_top]
    defines: [BUILD_SAMPLE_BITS=16, BUILD_NOISE_FLOOR=11, ACQ_CALIBRATED]
"""


def _pipeline_stage(name: str, offset: int) -> str:
    return f"""\
module {name} (
    input logic clk,
    input logic reset_n,
    input logic [`ACQ_BITS-1:0] sample_i,
    input logic valid_i,
    output logic [`ACQ_BITS-1:0] sample_o,
    output logic valid_o
);
    import measurement_pkg::*;
    sample_t adjusted;
    assign adjusted = sample_i + sample_t'(({offset} + acq_noise_floor) * GainScale);
    capture_ff #(.Width(`ACQ_BITS)) data_ff (
        .clk(clk), .reset_n(reset_n), .d(adjusted), .q(sample_o)
    );
    sample_valid valid_pipe (.clk(clk), .reset_n(reset_n), .valid_i(valid_i), .valid_o(valid_o));
endmodule
"""


def _channel(index: int) -> str:
    chain = "\n".join(
        f"""\
    stage_{index:02d}_{stage:02d} pipe_{stage} (
        .clk(clk), .reset_n(reset_n),
        .sample_i(samples[{stage}]), .valid_i(valid[{stage}]),
        .sample_o(samples[{stage + 1}]), .valid_o(valid[{stage + 1}])
    );"""
        for stage in range(_STAGES)
    )
    return f"""\
module channel_{index:02d} (
    input logic clk,
    input logic reset_n,
    input logic [`ACQ_BITS-1:0] sample_i,
    input logic valid_i,
    output logic [`ACQ_BITS-1:0] sample_o,
    output logic valid_o
);
    logic [`ACQ_BITS-1:0] samples [0:{_STAGES}];
    logic valid [0:{_STAGES}];
    assign samples[0] = sample_i;
    assign valid[0] = valid_i;
{chain}
    assign sample_o = samples[{_STAGES}];
    assign valid_o = valid[{_STAGES}];
endmodule
"""


def _acquisition_top() -> str:
    channels = "\n".join(
        f"""\
    channel_{index:02d} channel_{index} (
        .clk(clk), .reset_n(reset_n),
        .sample_i(samples_i[{index}]), .valid_i(valid_i[{index}]),
        .sample_o(captured[{index}]), .valid_o(valid_o[{index}])
    );"""
        for index in range(_CHANNELS)
    )
    return f"""\
module acquisition_top (
    input logic clk,
    input logic reset_n,
    input logic [`ACQ_LANES-1:0][`ACQ_BITS-1:0] samples_i,
    input logic [`ACQ_LANES-1:0] valid_i,
    output logic [`ACQ_LANES-1:0][`ACQ_BITS-1:0] samples_o,
    output logic [`ACQ_LANES-1:0] valid_o
);
    import measurement_pkg::*;
    logic [`ACQ_LANES-1:0][`ACQ_BITS-1:0] captured;
{channels}
`ifdef ACQ_CALIBRATED
    for (genvar lane = 0; lane < `ACQ_LANES; ++lane) begin : gen_calibration
        calibration trim (.sample_i(captured[lane]), .sample_o(samples_o[lane]));
    end
`else
    assign samples_o = captured;
`endif
endmodule
"""


def _unused_models(bank: str) -> dict[str, str]:
    return {
        f"models/{bank}/unused_{bank}_{index:03d}.v": (
            f"module unused_{bank}_{index:03d}(input a, b, output y);\n"
            f"  assign y = a {'&' if index % 2 else '|'} b;\n"
            "endmodule\n"
        )
        for index in range(_SPARE_MODELS)
    }


def _project_files() -> dict[str, str]:
    files = {
        "sources.yaml": _MANIFEST,
        "rtl/design/acquisition_top.sv": _acquisition_top(),
        "rtl/design/measurement_pkg.sv": """\
package measurement_pkg;
    typedef logic [`ACQ_BITS-1:0] sample_t;
    localparam int GainScale = 1;
endpackage
""",
        "rtl/unit_constants.sv": '`include "measurement_constants.svh"\n',
        "rtl/include/measurement_constants.svh": """\
`ifndef ACQ_MEASUREMENT_CONSTANTS
`define ACQ_MEASUREMENT_CONSTANTS
`include "noise_config.svh"
localparam int acq_configured_bits = `ACQ_BITS;
`endif
""",
        "rtl/include/noise_config.svh": """\
`ifndef ACQ_NOISE_CONFIG
`define ACQ_NOISE_CONFIG
localparam int acq_noise_floor = `BUILD_NOISE_FLOOR;
`endif
""",
        "rtl/config/width_alias.svh": "`define ACQ_BITS `ACQ_SAMPLE_BITS\n",
        "rtl/config/sample_config.svh": (
            f"`define ACQ_SAMPLE_BITS `BUILD_SAMPLE_BITS\n`define ACQ_LANES {_CHANNELS}\n"
        ),
        "rtl/calibration.sv": """\
module calibration (
    input logic [`ACQ_BITS-1:0] sample_i,
    output logic [`ACQ_BITS-1:0] sample_o
);
    assign sample_o = sample_i ^ acq_configured_bits'('h15);
endmodule
""",
        "models/technology/capture_ff.sv": """\
module capture_ff #(parameter int Width = 1) (
    input logic clk,
    input logic reset_n,
    input logic [Width-1:0] d,
    output logic [Width-1:0] q
);
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) q <= '0;
        else q <= d;
    end
endmodule
""",
        "models/stdlib/sample_valid.v": """\
module sample_valid(input clk, reset_n, valid_i, output reg valid_o);
    always @(posedge clk or negedge reset_n) begin
        if (!reset_n) valid_o <= 1'b0;
        else valid_o <= valid_i;
    end
endmodule
""",
    }
    for channel in range(_CHANNELS):
        files[f"rtl/channels/channel_{channel:02d}.sv"] = _channel(channel)
        for stage in range(_STAGES):
            name = f"stage_{channel:02d}_{stage:02d}"
            files[f"rtl/stages/{name}.sv"] = _pipeline_stage(name, channel + stage)
    files.update(_unused_models("technology"))
    files.update(_unused_models("stdlib"))
    return files


def _lint(inputs: SourceList, cwd: Path) -> None:
    executable = which("verilator-cli") or which("verilator")
    assert executable is not None, "Install Verilator to run the RTL corpus tests"
    result = run(  # noqa: S603 - Execute the installed Verilator with local corpus inputs.
        [
            executable,
            "--lint-only",
            "--top-module",
            inputs.tops[0],
            *(f"-I{path}" for path in inputs.incdirs),
            *(f"-D{define}" for define in inputs.defines),
            *map(str, inputs.files),
        ],
        cwd=cwd,
        check=False,
        text=True,
        capture_output=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _acquisition_files(*, discover_packages: bool) -> dict[str, str]:
    files = _project_files()
    if discover_packages:
        manifest = _MANIFEST.replace("    incdirs: [rtl/include]\n", "")
        files["sources.yaml"] = manifest.replace(
            "rtl/config/*.svh]", "rtl/config/*.svh, rtl/include/noise*.svh]"
        )
        measurement = files.pop("rtl/design/measurement_pkg.sv")
        files["rtl/include/measurement_pkg.svh"] = measurement.replace(
            "localparam int GainScale = 1;",
            "import acquisition_scale_pkg::*; localparam int GainScale = DefaultGain;",
        )
        files["rtl/include/acquisition_scale_pkg.svh"] = (
            "package acquisition_scale_pkg; localparam int DefaultGain = 1; endpackage\n"
        )
    return files


@pytest.mark.parametrize("target", ["capture", "calibrated"])
@pytest.mark.parametrize("discover_packages", [False, True], ids=("listed", "discovered"))
def test_acquisition_pipeline_single_unit(
    tmp_path: Path, target: str, *, discover_packages: bool
) -> None:
    root = tmp_path / "acquisition"
    write_files(root, _acquisition_files(discover_packages=discover_packages))
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, write_rtl_recipe(root, Ref("fixture.acquisition/1.0")))
    inputs = source_list(catalog, recipe, target=target, single_unit=True)

    assert len(inputs.files) > 250
    assert (root / "rtl/include/noise_config.svh" in inputs.files) is discover_packages
    assert validate_single_unit(inputs).diagnostics

    ordered = order_single_unit(inputs)
    narrowed = narrow_single_unit(ordered)
    names = tuple(path.name for path in narrowed.files)
    assert len(ordered.files) - len(narrowed.files) == 2 * _SPARE_MODELS
    assert names.index("width_alias.svh") < names.index("unit_constants.sv")
    assert names.index("sample_config.svh") < names.index("acquisition_top.sv")
    package_name = "measurement_pkg.svh" if discover_packages else "measurement_pkg.sv"
    assert names.index(package_name) < names.index("acquisition_top.sv")
    if discover_packages:
        assert names.index("acquisition_scale_pkg.svh") < names.index(package_name)
        assert root / "rtl/include" in narrowed.incdirs
    assert {"measurement_constants.svh", "noise_config.svh"}.isdisjoint(names)
    assert {"capture_ff.sv", "sample_valid.v"}.issubset(names)
    assert all(not name.startswith("unused_") for name in names)
    assert ("calibration.sv" in names) == (target == "calibrated")
    assert not validate_single_unit(narrowed).diagnostics
    _lint(narrowed, root)


_PACKET_BANKS = 8
_QUEUES_PER_BANK = 24


def _packet_queue(name: str, mask: int) -> str:
    return f"""\
module {name} (
    input logic clk,
    input logic push,
    input packet_pkg::packet_t payload,
    output packet_pkg::packet_t queued
);
    import packet_pkg::*;
    import queue_policy_pkg::*;
    always_ff @(posedge clk)
        if (push) queued <= tag_packet(payload, packet_t'({mask}));
endmodule
"""


def _packet_bank(bank: int) -> str:
    queues = "\n".join(
        f"    queue_{bank}_{index} u{index} "
        f"(.clk(clk), .push(push), .payload(payload), .queued(packets[{index}]));"
        for index in range(_QUEUES_PER_BANK)
    )
    reduction = " ^ ".join(f"packets[{index}]" for index in range(_QUEUES_PER_BANK))
    return f"""\
module packet_bank_{bank} (
    input logic clk,
    input logic push,
    input packet_pkg::packet_t payload,
    output packet_pkg::packet_t digest
);
    packet_pkg::packet_t packets [{_QUEUES_PER_BANK}];
{queues}
    assign digest = {reduction};
endmodule
"""


def _packet_router() -> str:
    banks = "\n".join(
        f"    packet_bank_{bank} bank{bank} "
        f"(.clk(clk), .push(push && !rst), .payload(payload), .digest(digests[{bank}]));"
        for bank in range(_PACKET_BANKS)
    )
    reduction = " ^ ".join(f"digests[{bank}]" for bank in range(_PACKET_BANKS))
    return f"""\
module packet_router (
    input logic clk,
    input logic reset_in,
    input logic push,
    input packet_pkg::packet_t payload,
    output packet_pkg::packet_t digest
);
    logic rst;
    assign rst = (reset_in == `ROUTER_RESET_ACTIVE);
    packet_pkg::packet_t digests [{_PACKET_BANKS}];
{banks}
    assign digest = {reduction};
endmodule
"""


def _packet_router_files() -> dict[str, str]:
    files = {
        "sources.yaml": """\
filesets:
  rtl: {add: [rtl]}
targets:
  synth: {filesets: [rtl], tops: [packet_router]}
""",
        ".vectra.yaml": "experimental: {single_unit: order}\n",
        "rtl/a_packet_router.sv": _packet_router(),
        "rtl/z_packet_pkg.sv": """\
package packet_pkg;
    typedef logic [15:0] packet_t;
endpackage
""",
        "rtl/y_queue_policy_pkg.sv": """\
package queue_policy_pkg;
    import packet_pkg::*;
    function automatic packet_t tag_packet(packet_t payload, packet_t mask);
        return payload ^ mask;
    endfunction
endpackage
""",
        "rtl/config/reset.svh": "`define ROUTER_RESET_ACTIVE 1'b0\n",
    }
    for bank in range(_PACKET_BANKS):
        files[f"rtl/banks/packet_bank_{bank}.sv"] = _packet_bank(bank)
        for index in range(_QUEUES_PER_BANK):
            mask = bank * _QUEUES_PER_BANK + index
            name = f"queue_{bank}_{index}"
            files[f"rtl/queues/{name}.sv"] = _packet_queue(name, mask)
    return files


def test_order_nearly_separable_packet_router(tmp_path: Path) -> None:
    root = tmp_path / "packet-router"
    write_files(root, _packet_router_files())
    config = VectraConfig.load(root / ".vectra.yaml")
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, write_rtl_recipe(root, Ref("fixture.packet-router/1.0")))
    raw = source_list(catalog, recipe, target="synth", single_unit=True)
    assert len(raw.files) == 3 + _PACKET_BANKS * (1 + _QUEUES_PER_BANK)
    assert raw.files[0].name == "a_packet_router.sv"
    assert validate_single_unit(raw).diagnostics

    ordered = source_list(catalog, recipe, target="synth", config=config)

    assert ordered.single_unit
    assert set(ordered.files) - set(raw.files) == {root / "rtl/config/reset.svh"}
    assert set(raw.files).issubset(ordered.files)
    assert tuple(path.name for path in ordered.package_files) == (
        "z_packet_pkg.sv",
        "y_queue_policy_pkg.sv",
    )
    names = tuple(path.name for path in ordered.files)
    assert names.index("reset.svh") < names.index("a_packet_router.sv")
    assert names.index("y_queue_policy_pkg.sv") < names.index("queue_0_0.sv")
    assert order_single_unit(ordered) == ordered
    assert not validate_single_unit(ordered).diagnostics
    _lint(ordered, root)
