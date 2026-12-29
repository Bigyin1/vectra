"""Configure VCS compilation and the dependent simv target through Edalize."""

from pathlib import Path
from typing import Any

from .edam import Simulation, SimulationMode


def configure(sim: Simulation, folder: Path) -> Any:
    debug = not any(arg.startswith("-debug_access") for arg in sim.settings.build_options)
    interactive = sim.mode is not SimulationMode.SIM or "-gui" in sim.settings.run_options
    extra = ("-debug_access+all",) if debug and interactive else ()
    project = sim.create_project(
        folder,
        "vcs",
        binary_name="simv",
        vcs_options=sim.compile_options("-sverilog", extra=extra),
        **{"2_stage_flow": True},
    )
    if debug and not interactive:
        # A project generated for batch mode can also be used with make -B gui.
        for rule in project.commands.commands:
            if rule.targets == ["simv"]:
                rule.commands[0].append(
                    "$(if $(filter gui elab,$(MAKECMDGOALS)),-debug_access+all)"
                )
    sim.add_targets(project, "vcs")
    project.configure()
    return project
