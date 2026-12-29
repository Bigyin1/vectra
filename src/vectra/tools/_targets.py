"""List RTL choices from a working recipe or a resolved Conan input."""

import json
from pathlib import Path
from typing import Annotated

import typer

from .._internal.rtl.resolution.packages import resolve_source_root
from .._internal.rtl.sources.manifest import SourcesManifest
from ._options import DevOption, RecipeOption, catalog_for_context, command_errors


def targets(
    ctx: typer.Context,
    *,
    recipe: RecipeOption = Path("conanfile.py"),
    input_name: Annotated[
        str | None,
        typer.Option("--input", help="Conan name of a dependency with sources.yaml."),
    ] = None,
    dev: DevOption = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print targets and tops as JSON.")
    ] = False,
) -> None:
    """List declared targets and tops for this recipe or a dependency."""
    with command_errors():
        catalog = catalog_for_context(ctx)
        project = catalog.read_recipe(recipe)
        if input_name is not None:
            _, ref, root = resolve_source_root(catalog, project, input_name=input_name, dev=dev)
            manifest = root.manifest
        else:
            ref = project._package_ref
            manifest = SourcesManifest.local(recipe.resolve().parent)
        choices = {name: list(dict.fromkeys(t.tops or ())) for name, t in manifest.targets.items()}
        if as_json:
            typer.echo(json.dumps({"ref": str(ref), "targets": choices}))
        else:
            for name, tops in choices.items():
                typer.echo(" ".join([name, *tops]))
