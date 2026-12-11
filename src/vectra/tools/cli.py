"""Reusable Typer commands; requires the vectra[cli] optional dependency."""

import logging
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, redirect_stderr
from enum import Enum
from functools import partial
from pathlib import Path
from typing import Annotated, TextIO, cast

import typer
from rich.console import Console

from .._internal.client.output import conan_log_level
from .._internal.rtl.report import source_list_yaml
from ..api.catalog import Catalog
from ..api.errors import CatalogError, InvalidPackage
from ..api.recipes import RtlRecipe
from ..api.records import Ref
from ..api.rtl import BuildContext, SourceList, source_list
from ..api.single_unit import validate_single_unit
from ..api.workspace import Workspace
from ._completion import RtlTarget, RtlTop, _empty_build_context, rtl_top_argument
from ._tree import dependency_tree


class _LogLevel(str, Enum):
    QUIET = "quiet"
    WARNING = "warning"
    STATUS = "status"
    DEBUG = "debug"


class _CliLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        typer.echo(f"vectra: {record.getMessage()}", err=True)


_CLI_LOG_HANDLER = _CliLogHandler()
_VECTRA_LOG_LEVELS = {
    _LogLevel.QUIET: logging.ERROR,
    _LogLevel.WARNING: logging.WARNING,
    _LogLevel.STATUS: logging.INFO,
    _LogLevel.DEBUG: logging.DEBUG,
}


@contextmanager
def _vectra_log_level(level: _LogLevel) -> Iterator[None]:
    logger = logging.getLogger("vectra")
    previous_level, previous_propagate = logger.level, logger.propagate
    handler_present = _CLI_LOG_HANDLER in logger.handlers
    logger.addHandler(_CLI_LOG_HANDLER)
    logger.setLevel(_VECTRA_LOG_LEVELS[level])
    logger.propagate = False
    try:
        yield
    finally:
        if not handler_present:
            logger.removeHandler(_CLI_LOG_HANDLER)
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate


def _set_log_level(ctx: typer.Context, value: _LogLevel | None) -> _LogLevel | None:
    if value is not None and not ctx.resilient_parsing:
        ctx.with_resource(conan_log_level(value.value))
        ctx.with_resource(_vectra_log_level(value))
    return value


LogLevelOption = Annotated[
    _LogLevel | None,
    typer.Option(
        "--log-level",
        callback=_set_log_level,
        help="Log level for Vectra and Conan. Defaults to warning. "
        "CONAN_LOG_LEVEL overrides Conan verbosity.",
    ),
]


class _DiagnosticLog:
    def __init__(self, terminal: TextIO, log: TextIO) -> None:
        self._terminal = terminal
        self._log = log

    def write(self, text: str) -> int:
        written = self._terminal.write(text)
        self._log.write(text)
        return written

    def flush(self) -> None:
        self._terminal.flush()
        self._log.flush()

    def __getattr__(self, name: str) -> object:
        return getattr(self._terminal, name)


def _set_log_file(ctx: typer.Context, path: Path | None) -> Path | None:
    if path is None or ctx.resilient_parsing:
        return path
    try:
        log = ctx.with_resource(
            path.expanduser().open("a", encoding="utf-8", errors="backslashreplace")
        )
    except (OSError, RuntimeError) as error:
        raise typer.BadParameter(str(error), param_hint="--log-file") from error
    ctx.with_resource(redirect_stderr(cast(TextIO, _DiagnosticLog(sys.stderr, log))))
    return path


LogFileOption = Annotated[
    Path | None,
    typer.Option(
        "--log-file",
        dir_okay=False,
        callback=_set_log_file,
        help="Append diagnostics from stderr to this file.",
    ),
]

ProjectDir = Annotated[Path, typer.Option(help="Project containing conanws.yml.")]
SourceDirectory = Annotated[
    Path | None,
    typer.Option(help="Git checkout root. The package supplies the recipe subdirectory."),
]

_RecipePath = Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)]
RecipeOption = Annotated[
    Path, typer.Option("--recipe", exists=True, dir_okay=False, readable=True, help="Recipe file.")
]
_CompileInputsOutput = Annotated[
    Path | None,
    typer.Option("--output", "-o", dir_okay=False, writable=True, help="Write YAML to this file."),
]


@contextmanager
def _command_errors() -> Iterator[None]:
    try:
        yield
    except (CatalogError, OSError, ValueError, TypeError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error


def _catalog(ctx: typer.Context) -> Catalog:
    factory = Catalog if ctx.obj is None else cast(Callable[[], Catalog], ctx.obj)
    return factory()


def _workspace(ctx: typer.Context, project_dir: Path) -> Workspace:
    return Workspace(_catalog(ctx), project_dir / "conanws.yml")


def _init(ctx: typer.Context, project_dir: ProjectDir = Path(".")) -> None:
    """Initialize a native workspace."""
    with _command_errors():
        _workspace(ctx, project_dir).init()


def _add(ctx: typer.Context, directory: Path, project_dir: ProjectDir = Path(".")) -> None:
    """Register an existing package directory with Conan."""
    with _command_errors():
        source = directory.expanduser().resolve()
        _workspace(ctx, project_dir).add(source)
        typer.echo(source)


def _open(
    ctx: typer.Context,
    ref: str,
    project_dir: ProjectDir = Path("."),
    directory: SourceDirectory = None,
) -> None:
    """Obtain a package repository and register it in the workspace."""
    with _command_errors():
        typer.echo(_workspace(ctx, project_dir).open(Ref(ref), directory=directory))


def _remove(ctx: typer.Context, directory: Path, project_dir: ProjectDir = Path(".")) -> None:
    """Unregister a directory while preserving its contents."""
    with _command_errors():
        _workspace(ctx, project_dir).remove(directory)
        typer.echo(f"Removed {directory}")


def _list(ctx: typer.Context, project_dir: ProjectDir = Path(".")) -> None:
    """List package references and paths of registered editable packages."""
    with _command_errors():
        for ref, path in sorted(_workspace(ctx, project_dir).members.items()):
            typer.echo(f"{ref}\t{path}")


def add_lock_command(
    app: typer.Typer, *, catalog_factory: Callable[[typer.Context], Catalog] = _catalog
) -> None:
    """Register ``lock`` with the flow's catalog and native Conan lockfile format."""

    @app.command()
    def lock(
        ctx: typer.Context,
        path: _RecipePath = Path("conanfile.py"),
        *,
        update: Annotated[
            bool, typer.Option("--update", help="Check the remote for revisions.")
        ] = False,
    ) -> None:
        """Create or refresh conan.lock next to the recipe."""
        with _command_errors():
            catalog = catalog_factory(ctx)
            typer.echo(catalog._client.create_lockfile(path.resolve(), update=update))


def add_compile_inputs_command(
    app: typer.Typer,
    *,
    catalog_factory: Callable[[typer.Context], Catalog] = _catalog,
    context_factory: Callable[[typer.Context], BuildContext] = _empty_build_context,
) -> None:
    """Register ``compile-inputs`` on a flow's CLI.

    The default uses the catalog factory in ``ctx.obj`` or the standard Conan
    configuration. The optional build context factory supplies the flow's
    selector values for source resolution and shell completion.
    """

    @app.command()
    def compile_inputs(  # noqa: PLR0913 - Each option maps to a CLI parameter.
        ctx: typer.Context,
        top: Annotated[str | None, rtl_top_argument(context_factory)] = None,
        *,
        path: RecipeOption = Path("conanfile.py"),
        target: RtlTarget = None,
        output: _CompileInputsOutput = None,
        check_single_unit: Annotated[
            bool,
            typer.Option("--check-single-unit", help="Validate the declared order with PySlang."),
        ] = False,
        exclude_macros: Annotated[
            bool, typer.Option("--exclude-macros", help="Leave out hard macro RTL models.")
        ] = False,
    ) -> None:
        """Show the resolved RTL compilation inputs as YAML."""
        with _command_errors():
            catalog = catalog_factory(ctx)
            recipe = catalog.read_recipe(path)
            if not isinstance(recipe, RtlRecipe):
                raise InvalidPackage(f"{path} must inherit from RtlRecipe")
            resolved = source_list(
                catalog,
                recipe,
                top,
                target=target,
                context=context_factory(ctx),
                exclude_macros=exclude_macros,
                single_unit=check_single_unit,
            )
            if check_single_unit:
                _report_single_unit(resolved)
            report = source_list_yaml(resolved)
            if output is None:
                typer.echo(report, nl=False)
            else:
                output.write_text(report, encoding="utf-8")


def _report_single_unit(sources: SourceList) -> None:
    report = validate_single_unit(sources)
    if report.diagnostics:
        diagnostics = "\n".join(report.diagnostics)
        raise InvalidPackage(f"Single-unit compilation failed\n{diagnostics}")
    typer.echo("Single-unit compilation passed", err=True)
    for path in report.unused_files:
        typer.echo(f"Unused source: {path}", err=True)
    for path in report.unused_vlibs:
        typer.echo(f"Unused Verilog library: {path}", err=True)


def add_tree_command(
    app: typer.Typer, *, catalog_factory: Callable[[typer.Context], Catalog] = _catalog
) -> None:
    """Register ``tree`` to show the recipe's resolved Conan dependencies."""

    @app.command()
    def tree(ctx: typer.Context, *, path: RecipeOption = Path("conanfile.py")) -> None:
        """Show the dependency tree. (*) marks a subtree shown above."""
        with _command_errors():
            catalog = catalog_factory(ctx)
            graph = catalog.read_recipe(path)._resolve(catalog)
            Console().print(dependency_tree(graph), soft_wrap=True)


def create_workspace_app(*, catalog_factory: Callable[[], Catalog] = Catalog) -> typer.Typer:
    """Build a workspace group for app.add_typer(..., name="workspace").

    The factory is called only when a command runs, never for help. It can return
    the flow's configured Catalog. Explicit Conan options select the catalog
    for that invocation.
    """
    app = typer.Typer(
        no_args_is_help=True, add_completion=False, help="Manage editable dependencies."
    )

    @app.callback()
    def configure(
        ctx: typer.Context,
        conan_home: Path | None = None,
        remote: str | None = None,
        _log_level: LogLevelOption = None,
        _log_file: LogFileOption = None,
    ) -> None:
        ctx.obj = (
            catalog_factory
            if conan_home is None and remote is None
            else partial(Catalog, conan_home, remote=remote)
        )

    app.command("add")(_add)
    app.command("init")(_init)
    app.command("open")(_open)
    app.command("remove")(_remove)
    app.command("list")(_list)
    return app


__all__ = [
    "LogFileOption",
    "LogLevelOption",
    "RecipeOption",
    "RtlTarget",
    "RtlTop",
    "add_compile_inputs_command",
    "add_lock_command",
    "add_tree_command",
    "create_workspace_app",
    "rtl_top_argument",
]
