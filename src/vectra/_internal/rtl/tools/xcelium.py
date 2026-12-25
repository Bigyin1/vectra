"""Configure an Xcelium snapshot and optional simulation through Edalize."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any

from .edam import Simulation, SimulationMode


def configure(sim: Simulation, folder: Path) -> Any:
    project = sim.create_project(folder, "xcelium", xrun_options=sim.compile_options("-sv"))
    # Edalize adds this for per-file defines. Vectra uses only global defines
    # in xrun.f, and some Xcelium releases reject the option.
    flag = "-enable_cmdline_define_redefinition"
    for rule in project.commands.commands:
        for argv in rule.commands:
            if argv[:2] == ["xrun", "-elaborate"] and flag in argv:
                argv.remove(flag)

    if sim.mode is not SimulationMode.ELAB:
        sim.add_run_target(project, "xcelium")
    # Edalize 0.6.8 prints the raw xrun.f options during configuration.
    with redirect_stdout(StringIO()):
        project.configure()
    return project
