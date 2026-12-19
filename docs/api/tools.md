# Configuration, CLI and testing

[API reference](README.md) · [Project settings](../configuration.md) · [Building a CLI](../advanced/cli.md)

## Configuration and logging

`vectra.api.config.VectraConfig()` supplies defaults. Use `VectraConfig.load(path)`
to read a specific YAML file. For `source_list` or `RtlContext`, use the subclass
`vectra_rtl.config.RtlConfig`. Flow-specific top-level settings are available through `model_extra`.

| Type | Settings |
| --- | --- |
| `VectraConfig` | `log_level`, `log_file`, `diagnostics` |
| `RtlConfig` | Adds `sort_packages`, `single_unit`, `auto_incdirs`, `tool_cwd`, `slang` |
| `SlangOptions` | `timescale`, `compat_vcs`, `warnings`, `local_only`, `args`, `report` |
| `DiagnosticsOptions` | `max_items`, `max_errors`, `file_links` |
| `LogLevel` | `QUIET`, `WARNING`, `STATUS`, `DEBUG` |

`vectra.get_logger(name)` returns a named Python logger that follows Vectra's
CLI settings. `vectra.timed(label, *, logger=None)` is a context manager
that logs the start, outcome and elapsed time at INFO level.

```python
from vectra import get_logger, timed
from vectra.api.catalog import Catalog
from vectra.api.recipes import PackageRecipe


def load_project() -> PackageRecipe:
    log = get_logger(__name__)
    with timed("Read recipe", logger=log):
        return Catalog().read_recipe()
```

Call `load_project()` in a directory with a Vectra `conanfile.py`.

## CLI registration

Install `vectra[cli]` for the general helpers in `vectra.tools.cli`.
For RTL projects install `vectra-rtl[cli]` and import the initialization,
Slang and completion helpers, `rtl_command`, `ConfigOption` and `vectra_config`
from `vectra_rtl.cli`. This pair of configuration helpers returns `RtlConfig`.
The registration functions add commands to the supplied Typer application.
The [CLI guide](../advanced/cli.md) shows a complete application.

| Call | Effect |
| --- | --- |
| `add_init_rtl_project_command(app, name="init", post_init=None)` | Create starter files and call an optional flow hook |
| `add_lock_command(app)` | Register `lock` for a recipe's Conan lockfile |
| `add_tree_command(app)` | Register `tree` for the dependency graph |
| `add_stage_commands(app, recipe_factory=...)` | Register `stages` and `stage-lock`. The optional factory takes `(ctx, catalog, path)` and returns a primary `StageRecipe`. |
| `add_slang_command(app, context_factory=...)` | Register `slang`. The optional factory takes a Typer context and returns a `BuildContext`. |
| `create_workspace_app(catalog_factory=Catalog)` | Return a Typer group to mount with `app.add_typer` |

`post_init` receives an `RtlInitContext` with `project_dir`, `package`,
`version` and `created_files`. Paths are absolute. The hook runs even if
the command created no new files.

Lock, tree, stage and Slang registration accept a keyword-only
`catalog_factory(ctx)`. By default they use the zero-argument factory in
`ctx.obj` or construct a `Catalog`. The workspace group takes its own
zero-argument factory.

## Command inputs

- `recipe_command(ctx, path)` yields `(catalog, recipe)` inside a `with` block.
  `rtl_command(ctx, path, *, build_context)` yields an `RtlContext` with the
  invocation settings. Both turn common command failures into CLI errors.
- `ConfigOption`, `LogLevelOption` and `LogFileOption` are Typer annotations.
  `vectra_config(ctx)` returns the effective `VectraConfig` for a command.
- `RecipeOption` selects the recipe file. The CLI annotation `RtlTarget`
  provides `--target` and `-t`. The enum in `vectra_rtl` defines the
  standard target names.
- `RtlTop` provides a positional top with completion. For context-dependent
  completion use `Annotated[str | None, rtl_top_argument(context_factory)]`.

## Testing

`vectra.testing.environment(root)` starts a disposable Conan registry and
yields a `TestEnvironment`. `catalog` reuses a client. `new_catalog(timeout=None)`
creates a separate home and cache against the same registry.

```python
from pathlib import Path

from vectra.testing import environment


def test_isolated_clients(tmp_path: Path) -> None:
    with environment(tmp_path) as env:
        assert env.server.running
        assert env.new_catalog() is not env.catalog
```

For control over the server lifecycle, `local_server(root)` yields a
`LocalServer`. `configure(home, local_sources=True)` prepares a client home.
Use `running`, `url` and `log_path` for inspection or `stop()`, `start()`
and `restart()` to simulate registry outages.
