"""Build a native SystemVerilog testbench with Verilator through Edalize."""

from pathlib import Path
from typing import Any

from .edam import Simulation


def configure(sim: Simulation, folder: Path) -> Any:
    project = sim.create_project(
        folder, "verilator", mode="binary", verilator_options=sim.compile_options()
    )
    sim.add_run_target(project, "verilator")
    project.configure()
    return project
