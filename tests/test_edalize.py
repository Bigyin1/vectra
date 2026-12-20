"""EDAM conversion, extension by a flow, and real simulator inputs."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from shutil import which

import pytest
from edalize.flows.lint import Lint  # type: ignore[import-untyped]
from edalize.flows.sim import Sim  # type: ignore[import-untyped]
from vectra_rtl import SourceList
from vectra_rtl.edalize import Edam, prepare, to_edam
from vectra_rtl.edalize.adapters import icarus, library_options, verilator

from tests.fixture_git import write_files
from vectra.api.errors import InvalidPackage


@pytest.fixture
def design(tmp_path: Path) -> SourceList:
    write_files(
        tmp_path,
        {
            "words.svh": "package words; localparam int width = `WIDTH; endpackage\n",
            "header.vh": "`define EXPECTED 8\n",
            "inc/valid.vh": "`define VALID 1\n",
            "lib/leaf.sv": "module leaf; endmodule\n",
            "cells.v": "module cell_model; endmodule\n",
            "model.v": "module model; endmodule\n",
            "tb.sv": """`include "valid.vh"
module tb;
  leaf u_leaf();
  cell_model u_cell();
  model u_model();
  initial begin
    if (!`VALID || words::width != `EXPECTED) $fatal(1, "wrong inputs");
    $display("PASS");
    $finish;
  end
endmodule
""",
        },
    )
    return SourceList(
        tuple(tmp_path / name for name in ("header.vh", "words.svh", "model.v", "tb.sv")),
        target="sim",
        tops=("tb",),
        defines=("SIM", "WIDTH=8"),
        incdirs=(tmp_path / "inc",),
        vlibs=(tmp_path / "cells.v", tmp_path / "lib"),
        blackbox_files=(tmp_path / "model.v",),
        blackbox_vlibs=(tmp_path / "cells.v",),
    )


def test_flow_can_supply_an_adapter(design: SourceList, tmp_path: Path) -> None:
    def custom(sources: SourceList, edam: Edam) -> None:
        edam["flow_options"] = {
            "tool": "xcelium",
            "xrun_options": ["-access", "+rwc", *library_options(sources.vlibs)],
        }

    edam = to_edam(design, top="tb", adapter=custom)
    assert edam["toplevel"] == "tb"
    assert [entry["name"] for entry in edam["files"]] == list(map(str, design.files))
    assert [entry["file_type"] for entry in edam["files"]] == [
        "verilogSource",
        "systemVerilogSource",
        "verilogSource",
        "systemVerilogSource",
    ]
    assert edam["parameters"]["SIM"]["default"] == "1"
    assert edam["parameters"]["WIDTH"]["default"] == "8"
    assert to_edam(design, top="tb")["flow_options"] == {}
    prepare(Sim, edam, work_dir=tmp_path)
    assert "tool_options" not in edam
    assert (tmp_path / "xrun.f").read_text().splitlines()[-6:] == [
        "-access",
        "+rwc",
        "-v",
        str(design.vlibs[0]),
        "-y",
        str(design.vlibs[1]),
    ]


def test_generation_preserves_units_and_options(design: SourceList, tmp_path: Path) -> None:
    sources = replace(design, single_unit=False, defines=("EXPR=a=b",))
    edam = to_edam(sources, top="tb", adapter=icarus)
    edam["flow_options"]["iverilog_options"].append("-Wall")
    prepare(Sim, edam, work_dir=tmp_path)
    assert "+define+EXPR=a=b" in (tmp_path / "vectra_tb.scr").read_text()
    makefile = (tmp_path / "Makefile").read_text()
    assert "-g2012 -u" in makefile and "-Wall" in makefile
    assert f"-l {design.vlibs[0]} -y {design.vlibs[1]}" in makefile
    with pytest.raises(InvalidPackage, match="single_unit"):
        to_edam(sources, top="tb", adapter=verilator)


def test_invalid_inputs_are_not_silently_dropped(design: SourceList) -> None:
    with pytest.raises(InvalidPackage, match="single value"):
        to_edam(replace(design, defines=("N=1", "N=2")), top="tb")
    with pytest.raises(InvalidPackage, match="Invalid EDAM definition"):
        to_edam(replace(design, defines=("=1",)), top="tb")
    with pytest.raises(InvalidPackage, match="top name"):
        to_edam(design, top="../tb")
    with pytest.raises(InvalidPackage, match="No compilation inputs"):
        to_edam(SourceList((), "sim"), top="tb")
    with pytest.raises(InvalidPackage, match="Unsupported EDAM"):
        to_edam(SourceList((Path("other.xyz"),), "sim"), top="tb")
    with pytest.raises(InvalidPackage, match="Makefiles"):
        to_edam(SourceList((Path("two words.sv"),), "sim"), top="tb", adapter=icarus)


@pytest.mark.skipif(not all(map(which, ("make", "iverilog", "vvp"))), reason="requires Icarus")
def test_icarus_executes_and_rebuilds_after_header_edits(
    design: SourceList, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    edam = to_edam(design, top="tb", adapter=icarus)
    project = prepare(Sim, edam, work_dir=tmp_path / "build")
    project.build()
    project.run()
    assert "PASS" in capfd.readouterr().out
    (design.incdirs[0] / "valid.vh").write_text("`define VALID 0\n")
    project.build()
    with pytest.raises(RuntimeError, match="exited"):
        project.run()
    assert "wrong inputs" in capfd.readouterr().out


@pytest.mark.skipif(not which("make") or not which("verilator"), reason="requires Verilator")
def test_verilator_lint(design: SourceList, tmp_path: Path) -> None:
    edam = to_edam(design, top="tb", adapter=verilator)
    project = prepare(Lint, edam, work_dir=tmp_path / "lint")
    project.build()


def test_lint_projects_do_not_inherit_options(design: SourceList, tmp_path: Path) -> None:
    first = to_edam(design, top="tb", adapter=verilator)
    prepare(Lint, first, work_dir=tmp_path / "first")
    other = replace(design, vlibs=(), blackbox_vlibs=(), incdirs=())
    prepare(Lint, to_edam(other, top="tb", adapter=verilator), work_dir=tmp_path / "second")
    config = (tmp_path / "second/vectra_tb.vc").read_text()
    assert str(design.incdirs[0]) not in config
    assert str(design.vlibs[0]) not in config


def test_parameter_name_collision(design: SourceList) -> None:
    with pytest.raises(InvalidPackage, match=r"would ignore defines.*mode"):
        to_edam(replace(design, defines=("mode=1",)), top="tb", adapter=verilator)
