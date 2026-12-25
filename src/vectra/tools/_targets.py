"""List RTL choices without resolving a graph or preparing generated outputs."""

import json
from pathlib import Path
from typing import Annotated

import typer

from .._internal import PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST
from .._internal.config import _read_yaml
from .._internal.errors import InvalidPackage
from .._internal.rtl.sources.manifest import SourcesManifest
from ._options import RecipeOption, catalog_for_context, command_errors


def _installed_manifest(directory: Path, name: str) -> tuple[str, Path]:
    path = directory / ".vectra/inputs.yaml"
    groups = _read_yaml(path).get("inputs") if path.is_file() else {}
    entries = groups.get("rtl") if isinstance(groups, dict) else None
    for item in entries if isinstance(entries, list) else ():
        if not isinstance(item, dict) or item.get("name") != name:
            continue
        source, ref = item.get("source"), item.get("ref")
        if isinstance(source, str) and isinstance(ref, str):
            return ref, Path(source) / SOURCES_MANIFEST
    raise InvalidPackage(f"No installed RTL sources for {name} in {path}. Run vectra install.")


def targets(
    ctx: typer.Context,
    *,
    recipe: RecipeOption = Path("conanfile.py"),
    input_name: Annotated[str | None, typer.Option("--input", help="Installed RTL input.")] = None,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print targets and tops as JSON.")
    ] = False,
) -> None:
    """List declared targets and tops without installing dependencies."""
    with command_errors():
        directory = recipe.resolve().parent
        if input_name:
            ref, path = _installed_manifest(directory, input_name)
        else:
            project = catalog_for_context(ctx).read_recipe(recipe)
            if "rtl" not in project.pkg_types:
                raise InvalidPackage("Specify --input NAME to select an RTL input")
            ref = str(project._package_ref)
            path = directory / (
                SOURCES_MANIFEST if project.track_sources else PACKAGED_SOURCES_MANIFEST
            )
        manifest = SourcesManifest.load(path.parent, manifest_path=path)
        choices = {name: list(dict.fromkeys(t.tops or ())) for name, t in manifest.targets.items()}
        if as_json:
            typer.echo(json.dumps({"ref": ref, "targets": choices}))
        else:
            for name, tops in choices.items():
                typer.echo(" ".join([name, *tops]))
