"""Simulation presets and the shared low-level run command."""

from functools import partial
from pathlib import Path
from typing import Annotated, Literal

import typer

from .._internal.rtl.tools.edam import SimulationMode
from .._internal.rtl.tools.project import SimulationRequest
from .._internal.rtl.tools.simulation import Simulator
from ._completion import RtlTarget, RtlTop
from ._options import (
    DevOption,
    RtlFlags,
    catalog_for_context,
    command_errors,
    parse_flags,
    parse_tool_options,
)

_Recipe = Annotated[Path, typer.Option("--recipe", dir_okay=False, help="Recipe file.")]
_Setup = Annotated[
    bool, typer.Option("--setup-only", help="Write the project without running Make.")
]
_Replay = Annotated[
    bool, typer.Option("--run-only", help="Run the prepared project without rebuilding.")
]
_RunOptions = Annotated[
    list[str] | None, typer.Option("--run_options", help="Append simulation arguments. Repeatable.")
]


def run(  # noqa: PLR0913 - CLI options.
    ctx: typer.Context,
    top: RtlTop = None,
    *,
    tool: Annotated[Literal["xcelium", "vcs", "verilator"], typer.Option("--tool")],
    recipe: _Recipe = Path("conanfile.py"),
    target: RtlTarget = "sim",
    flags: RtlFlags = None,
    xrun_options: Annotated[list[str] | None, typer.Option("--xrun_options")] = None,
    vcs_options: Annotated[list[str] | None, typer.Option("--vcs_options")] = None,
    verilator_options: Annotated[list[str] | None, typer.Option("--verilator_options")] = None,
    run_options: _RunOptions = None,
    setup_only: _Setup = False,
    build_only: Annotated[
        bool, typer.Option("--build-only", help="Stop after elaboration.")
    ] = False,
    run_only: _Replay = False,
    dev: DevOption = True,
) -> None:
    """Prepare, build and run an RTL simulation. Pass --run_options=-gui for a GUI."""
    simulator = Simulator[tool.upper()]
    options = {
        "xrun_options": xrun_options,
        "vcs_options": vcs_options,
        "verilator_options": verilator_options,
    }
    selected = options.pop(simulator.option_name)
    for name, values in options.items():
        if values:
            raise typer.BadParameter(f"Use --{simulator.option_name} with {tool}, got --{name}")
    with command_errors():
        request = SimulationRequest(
            recipe=recipe,
            tool=simulator,
            top=top,
            target=target,
            flags=parse_flags(flags),
            dev=dev,
            setup_only=setup_only,
            run_only=run_only,
            build_only=build_only,
            build_options=parse_tool_options(selected),
            run_options=parse_tool_options(run_options),
        )
        for folder in request.execute(partial(catalog_for_context, ctx)):
            typer.echo(folder)


def _preset(commands: typer.Typer, tool: Simulator, mode: SimulationMode) -> None:
    help_text = {
        SimulationMode.SIM: f"Compile, elaborate and simulate with {tool.label}.",
        SimulationMode.ELAB: "Compile and elaborate without running simulation.",
        SimulationMode.GUI: f"Start an interactive {tool.label} simulation.",
    }

    @commands.command(mode.value, help=help_text[mode])
    def preset(  # noqa: PLR0913 - CLI options.
        ctx: typer.Context,
        top: RtlTop = None,
        *,
        recipe: _Recipe = Path("conanfile.py"),
        target: RtlTarget = "sim",
        flags: RtlFlags = None,
        build_options: Annotated[
            list[str] | None,
            typer.Option(
                f"--{tool.option_name}", help=f"Append {tool.label} build options. Repeatable."
            ),
        ] = None,
        run_options: _RunOptions = None,
        setup_only: _Setup = False,
        run_only: _Replay = False,
        dev: DevOption = True,
    ) -> None:
        if mode is SimulationMode.GUI:
            run_options = ["-gui", *(run_options or [])]
        ctx.invoke(
            run,
            ctx,
            top,
            tool=tool.key,
            recipe=recipe,
            target=target,
            flags=flags,
            dev=dev,
            setup_only=setup_only,
            build_only=mode is SimulationMode.ELAB,
            run_only=run_only,
            run_options=run_options,
            **{tool.option_name: build_options},
        )


def add_simulation_commands(app: typer.Typer) -> None:
    app.command()(run)
    for simulator in Simulator:
        commands = typer.Typer(
            no_args_is_help=True, help=f"Run RTL simulations with {simulator.label}."
        )
        for mode in simulator.modes:
            _preset(commands, simulator, mode)
        app.add_typer(commands, name=simulator.key)
