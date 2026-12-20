"""Run the example flow's optional simulators and linters."""

from pathlib import Path

import typer
from vectra_rtl import SourceList
from vectra_rtl.edalize import Adapter, Edam, prepare, to_edam

from vectra import timed
from vectra.api.errors import CatalogError, InvalidPackage


def run_eda(
    sources: SourceList,
    adapter: Adapter,
    *,
    work_root: Path,
    simulate: bool,
    generate_only: bool,
) -> None:
    """Prepare a separate project for each selected top using one shared source list."""
    if not sources.tops:
        raise InvalidPackage(f"Pass TOP or configure tops for target {sources.target!r}")
    for top in sources.tops:
        edam = to_edam(sources, top=top, adapter=adapter)
        tool = edam["flow_options"]["tool"]
        directory = work_root / tool / top
        try:
            _execute(edam, directory, simulate=simulate, generate_only=generate_only)
        except RuntimeError as error:
            raise CatalogError(f"{tool} failed for {top} in {directory}: {error}") from error


def _execute(edam: Edam, directory: Path, *, simulate: bool, generate_only: bool) -> None:
    try:
        from edalize.flows.lint import Lint  # type: ignore[import-untyped]
        from edalize.flows.sim import Sim  # type: ignore[import-untyped]
    except ModuleNotFoundError as error:
        raise CatalogError("Install vectra-rtl[edalize] to run this command") from error

    label = f"{edam['flow_options']['tool']} for {edam['toplevel']}"
    with timed(f"Preparing {label}"):
        project = prepare(Sim if simulate else Lint, edam, work_dir=directory)
    typer.echo(f"Generated {directory / 'Makefile'}")
    if generate_only:
        return
    with timed(f"Building {label}"):
        project.build()
    if simulate:
        with timed(f"Running {label}"):
            project.run()
