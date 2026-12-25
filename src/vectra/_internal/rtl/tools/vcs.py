"""Configure VCS compilation and the dependent simv target through Edalize."""

from pathlib import Path
from typing import Any

from .edam import Simulation, SimulationMode


def configure(sim: Simulation, folder: Path) -> Any:
    extra: tuple[str, ...] = ()
    if sim.mode is SimulationMode.GUI and not any(
        arg.startswith("-debug_access") for arg in sim.settings.args
    ):
        extra = ("-debug_access+all",)
    project = sim.create_project(
        folder,
        "vcs",
        binary_name="simv",
        vcs_options=sim.compile_options("-sverilog", extra=extra),
        run_options=sim.run_options(),
        **{"2_stage_flow": True},
    )
    if sim.mode is not SimulationMode.ELAB:
        # Edalize defines run independently of the build. Make must finish simv first.
        project.commands.add([], ["run"], [project.commands.default_target])
        project.commands.set_default_target("run")
    project.configure()
    return project
