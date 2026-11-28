"""Lint and simulate the ordered RTL inputs with Verilator."""

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from shutil import copyfile
from typing import cast

from .rtl import read_defines, read_source_list

_WARNINGS = ("-Wall", "-Wno-DECLFILENAME")


def _rtl_arguments(work: Path, defines: Sequence[str] = ()) -> list[str]:
    # Stage-specific values override a define with the same name in the RTL bundle.
    options = {
        define.partition("=")[0]: define for define in [*read_defines(work / "rtl"), *defines]
    }
    sources = read_source_list(work / "rtl")
    return [
        *(f"-D{define}" for define in options.values()),
        *(str(path.relative_to(work)) for path in sources),
    ]


def _run_verilator(work: Path, log: Path, options: Sequence[str]) -> None:
    with log.open("wb") as output:
        subprocess.run(  # noqa: S603 - All options are passed directly as arguments.
            ["verilator", *_WARNINGS, *options],  # noqa: S607 - Provided by the stage environment.
            cwd=work,
            stdout=output,
            stderr=subprocess.STDOUT,
            check=True,
        )


def lint(work: Path, log: Path, parameters: Mapping[str, object]) -> None:
    """Lint the selected RTL with warnings treated as errors."""
    _run_verilator(
        work, log, ["--lint-only", "--top-module", str(parameters["top"]), *_rtl_arguments(work)]
    )
    copyfile(log, work / "lint.log")


def _simulate(work: Path, log: Path, defines: Sequence[str]) -> None:
    (work / "testbench").rename(work / "testbench.sv")
    _run_verilator(
        work,
        log,
        [
            "--binary",
            "--top-module",
            "testbench",
            "--assert",
            "--timescale",
            "1ns/1ps",
            "-j",
            "2",
            *_rtl_arguments(work, defines),
            "testbench.sv",
        ],
    )
    with (work / "simulation.log").open("wb") as output:
        subprocess.run(
            ["./obj_dir/Vtestbench"],
            cwd=work,
            stdout=output,
            stderr=subprocess.STDOUT,
            check=True,
        )


def simulate(work: Path, log: Path, parameters: Mapping[str, object]) -> None:
    """Run the project's testbench against the supplied behavioral sources."""
    _simulate(work, log, cast(list[str], parameters.get("defines", [])))


def simulate_sram(work: Path, log: Path, parameters: Mapping[str, object]) -> None:
    """Specialize the shared SRAM testbench for the generated RTL."""
    _simulate(
        work,
        log,
        [
            f"TB_SRAM={parameters['top']}",
            f"TB_DEPTH={parameters['depth']}",
            f"TB_WIDTH={parameters['width']}",
        ],
    )
