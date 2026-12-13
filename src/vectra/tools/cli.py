"""Reusable Typer commands; requires the vectra[cli] optional dependency."""

import logging
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, redirect_stderr
from functools import partial
from pathlib import Path
from typing import Annotated, TextIO, cast

import typer
from rich.console import Console

from .._internal.log_sections import cli_message, diagnostic_settings, log_to_file
from .._internal.rtl.report import source_list_yaml
from .._internal.rtl.run_report import ReportWriteError, report_resolution_errors
from .._internal.rtl.single_unit.reduction import check_report
from ..api.catalog import Catalog
from ..api.config import (
    CONFIG_FILENAME,
    LogLevel,
    VectraConfig,
    _verbosity,
)
from ..api.errors import CatalogError, InvalidPackage
from ..api.recipes import RtlRecipe
from ..api.records import Ref
from ..api.rtl import BuildContext, source_list
from ..api.single_unit import RtlDiagnostic, SingleUnitReport
from ..api.workspace import Workspace
from ._check import show_check
from ._completion import (
    RtlTarget,
    RtlTop,
    _empty_build_context,
    rtl_top_argument,
)
from ._tree import dependency_tree

_CONFIG_KEY = "vectra.config"
_LOG_FILE_KEY = "vectra.cli_log_file"
_LOG_LEVEL_KEY = "vectra.cli_log_level"
_DEFAULT_CONFIG = VectraConfig()


class _CliLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        typer.echo(cli_message(self.format(record)), err=True)


_CLI_LOG_HANDLER = _CliLogHandler()


@contextmanager
def _vectra_log_level(level: LogLevel) -> Iterator[None]:
    logger = logging.getLogger("vectra")
    previous_propagate = logger.propagate
    handler_present = _CLI_LOG_HANDLER in logger.handlers
    logger.addHandler(_CLI_LOG_HANDLER)
    logger.propagate = False
    try:
        with _verbosity(level):
            yield
    finally:
        if not handler_present:
            logger.removeHandler(_CLI_LOG_HANDLER)
        logger.propagate = previous_propagate


def _set_log_level(ctx: typer.Context, value: LogLevel | None) -> LogLevel | None:
    if ctx.resilient_parsing:
        return value
    if value is not None:
        ctx.meta[_LOG_LEVEL_KEY] = value
        ctx.with_resource(_vectra_log_level(value))
    elif _CONFIG_KEY not in ctx.meta and _LOG_LEVEL_KEY not in ctx.meta:
        ctx.with_resource(_vectra_log_level(LogLevel.WARNING))
    return value


LogLevelOption = Annotated[
    LogLevel | None,
    typer.Option(
        "--log-level",
        callback=_set_log_level,
        help="Log level for Vectra and Conan. Defaults to warning. "
        "CONAN_LOG_LEVEL overrides Conan verbosity.",
    ),
]


def _load_vectra_config(ctx: typer.Context, path: Path | None) -> Path | None:
    if ctx.resilient_parsing:
        return path
    selected = Path(CONFIG_FILENAME) if path is None else path
    if path is None and not selected.exists():
        return None
    try:
        config = VectraConfig.load(selected)
    except InvalidPackage as error:
        raise typer.BadParameter(str(error), param_hint="--config") from error
    if _LOG_FILE_KEY not in ctx.meta and config.log_file is not None:
        _set_log_file(ctx, config.log_file)
    ctx.with_resource(diagnostic_settings(config.diagnostics))
    ctx.meta[_CONFIG_KEY] = config
    if _LOG_LEVEL_KEY not in ctx.meta:
        ctx.with_resource(_vectra_log_level(config.log_level or LogLevel.WARNING))
    return path


ConfigOption = Annotated[
    Path | None,
    typer.Option(
        "--config",
        dir_okay=False,
        help=f"Vectra settings file. Defaults to {CONFIG_FILENAME} in the working directory.",
        callback=_load_vectra_config,
    ),
]


def vectra_config(ctx: typer.Context) -> VectraConfig:
    """Get the flow's configuration, including its explicit log level."""
    config = cast(VectraConfig, ctx.meta.get(_CONFIG_KEY, _DEFAULT_CONFIG))
    return config.model_copy(
        update={
            "log_level": ctx.meta.get(_LOG_LEVEL_KEY, config.log_level),
            "log_file": ctx.meta.get(_LOG_FILE_KEY, config.log_file),
        }
    )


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
    ctx.meta[_LOG_FILE_KEY] = path
    ctx.with_resource(log_to_file(path, cli=True))
    ctx.with_resource(redirect_stderr(cast(TextIO, _DiagnosticLog(sys.stderr, log))))
    return path


LogFileOption = Annotated[
    Path | None,
    typer.Option(
        "--log-file",
        dir_okay=False,
        callback=_set_log_file,
        is_eager=True,  # Select the override before opening any configured file.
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
_ExcludeMacros = Annotated[
    bool, typer.Option("--exclude-macros", help="Leave out hard macro RTL models.")
]
_CompileInputsOutput = Annotated[
    Path | None,
    typer.Option("--output", "-o", dir_okay=False, writable=True, help="Write YAML to this file."),
]


@contextmanager
def _command_errors() -> Iterator[None]:
    try:
        yield
    except ReportWriteError as error:
        # The writer has already logged each failed destination.
        raise typer.Exit(1) from error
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


def add_init_rtl_project_command(app: typer.Typer, *, name: str = "init") -> None:
    """Register a project initializer on an RTL flow without requiring a Conan profile."""

    @app.command(name)
    def init_rtl_project(
        package: Annotated[
            str | None, typer.Argument(help="namespace.component (default local.<directory>).")
        ] = None,
        *,
        version: Annotated[str, typer.Option(help="Initial Conan version.")] = "0.1.0",
        project_dir: Annotated[
            Path, typer.Option(file_okay=False, help="RTL project directory.")
        ] = Path("."),
    ) -> None:
        """Create an RTL recipe, source manifest and project settings."""
        from ._init import initialize_project

        with _command_errors():
            for message in initialize_project(project_dir.resolve(), package, version):
                typer.echo(message)
            typer.echo(
                "Next, review the files and run the flow's lock command in the project directory."
            )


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


def _rtl_recipe(catalog: Catalog, path: Path) -> RtlRecipe:
    recipe = catalog.read_recipe(path)
    if not isinstance(recipe, RtlRecipe):
        raise InvalidPackage(f"{path} must inherit from RtlRecipe")
    return recipe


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
        exclude_macros: _ExcludeMacros = False,
    ) -> None:
        """Show the resolved RTL compilation inputs as YAML."""
        with _command_errors():
            config = vectra_config(ctx)
            with report_resolution_errors(config):
                catalog = catalog_factory(ctx)
                recipe = _rtl_recipe(catalog, path)
                context = context_factory(ctx)
            resolved = source_list(
                catalog,
                recipe,
                top,
                target=target,
                context=context,
                exclude_macros=exclude_macros,
                config=config,
            )
            report = source_list_yaml(resolved)
            if output is None:
                typer.echo(report, nl=False)
            else:
                output.write_text(report, encoding="utf-8")


def add_check_single_unit_command(
    app: typer.Typer,
    *,
    catalog_factory: Callable[[typer.Context], Catalog] = _catalog,
    context_factory: Callable[[typer.Context], BuildContext] = _empty_build_context,
) -> None:
    """Register a strict PySlang check independently of compile-inputs."""

    @app.command()
    def check_single_unit(
        ctx: typer.Context,
        top: Annotated[str | None, rtl_top_argument(context_factory)] = None,
        *,
        path: RecipeOption = Path("conanfile.py"),
        target: RtlTarget = None,
        exclude_macros: _ExcludeMacros = False,
    ) -> None:
        """Check file order and design diagnostics in the configured mode before narrowing."""
        config = vectra_config(ctx)
        with _check_output(config):
            with report_resolution_errors(config):
                catalog = catalog_factory(ctx)
                recipe = _rtl_recipe(catalog, path)
                context = context_factory(ctx)
            source_list(
                catalog,
                recipe,
                top,
                target=target,
                context=context,
                exclude_macros=exclude_macros,
                config=config,
            )


@contextmanager
def _check_output(config: VectraConfig) -> Iterator[None]:
    reports: list[SingleUnitReport] = []
    token = check_report.set(reports.append)
    try:
        yield
    except ReportWriteError as error:
        # The writer already logged each path and cause. Keep the actual check result.
        if reports:
            show_check(
                reports[-1],
                single_unit=config.single_unit,
                verbose=config.log_level == LogLevel.DEBUG,
            )
        raise typer.Exit(1) from error
    except (CatalogError, OSError, ValueError, TypeError) as error:
        if not reports or not reports[-1].diagnostics:
            reports.append(
                SingleUnitReport(
                    issues=(RtlDiagnostic("order_errors", "InputError", str(error)),),
                    unused_skipped_reason="input_error",
                )
            )
    finally:
        check_report.reset(token)
    report = reports[-1]
    show_check(report, single_unit=config.single_unit, verbose=config.log_level == LogLevel.DEBUG)
    if report.diagnostics:
        raise typer.Exit(1)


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
    "ConfigOption",
    "LogFileOption",
    "LogLevelOption",
    "RecipeOption",
    "RtlTarget",
    "RtlTop",
    "add_check_single_unit_command",
    "add_compile_inputs_command",
    "add_init_rtl_project_command",
    "add_lock_command",
    "add_tree_command",
    "create_workspace_app",
    "rtl_top_argument",
    "vectra_config",
]
