"""Install one working recipe's dependencies for local tools."""

from copy import deepcopy
from pathlib import Path

import yaml  # type: ignore[import-untyped]

from ...api import PackageRecipe
from ..errors import InvalidPackage
from .catalog import Catalog
from .graph import Dependency, Graph
from .records import Record


def _artifact(record: Record, role: str, name: str) -> Path:
    path = record.files.get(name)
    if path is None or not path.is_file():
        raise InvalidPackage(f"Missing artifact {role!r} from {record.ref}: {path or name}")
    return path


def _artifacts(dep: Dependency) -> dict[str, list[str]]:
    record = dep.record
    roles = dep.recipe.roles or {name: [name] for name in record.files}
    artifacts = {}
    for role, selection in roles.items():
        if isinstance(selection, list):
            artifacts[role] = [str(_artifact(record, role, name)) for name in selection]
        else:
            folder = dep.recipe.artifact_directory(dep.package, selection["directory"])
            if not folder.is_dir():
                raise InvalidPackage(f"Missing directory {role!r} from {record.ref}: {folder}")
            artifacts[role] = [str(folder)]
    return artifacts


def _entry(dep: Dependency, scope: str, *, direct: bool) -> dict[str, object]:
    record = dep.record
    item: dict[str, object] = {
        "ref": str(record.ref),
        **record.ref.to_dict(),
        "pkg_types": list(record.pkg_types),
        "scope": scope,
        "direct": direct,
        "artifacts": _artifacts(dep),
    }
    if (source := dep.source_directory()) is not None:
        item["source"] = str(source)
    if record.binary_ref:
        item["binary_ref"] = record.binary_ref
    return item


def install(
    catalog: Catalog, project: PackageRecipe, *, output_dir: Path | None = None, dev: bool = False
) -> Path:
    """List the project's inputs in Conan dependency order, grouped by declared type."""
    native = catalog.resolve(project, install=True, dev=dev)
    directory = output_dir or Path(project.recipe_folder) / ".vectra"
    graph = Graph(catalog, native, local=project._package_ref)
    groups: dict[str, list[dict[str, object]]] = {}
    for dep, scope, direct in graph.installation_inputs():
        entry = _entry(dep, scope, direct=direct)
        for group in dep.record.pkg_types:
            # Keep each group self-contained without YAML aliases.
            groups.setdefault(group, []).append(deepcopy(entry))

    path = directory / "inputs.yaml"
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"inputs": groups}, sort_keys=False), encoding="utf-8")
    return path
