"""Install one working recipe's dependencies for local tools."""

from pathlib import Path

import yaml  # type: ignore[import-untyped]

from ...api import PackageRecipe
from ..conan.graph import host_nodes
from ..errors import InvalidPackage
from ..rtl.metadata import has_rtl_inputs
from .catalog import Catalog
from .graph import Dependency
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


def _entry(dep: Dependency, scope: str) -> dict[str, object]:
    record = dep.record
    item: dict[str, object] = {
        "ref": str(record.ref),
        **record.ref.to_dict(),
        "scope": scope,
        "artifacts": _artifacts(dep),
    }
    if record.source is not None:
        item["source"] = str(dep.recipe_source_directory())
    if record.binary_ref:
        item["binary_ref"] = record.binary_ref
    return item


def install(
    catalog: Catalog, project: PackageRecipe, *, output_dir: Path | None = None, dev: bool = False
) -> Path:
    """Install dependencies and list direct inputs for the project's tools."""
    graph = catalog.resolve(project, install=True, dev=dev)

    groups: dict[str, list[dict[str, object]]] = {}
    inputs = (
        (scope, Dependency.load(catalog, node, installed=True))
        for scope, node in host_nodes(graph, direct=True)
    )
    for scope, dep in sorted(inputs, key=lambda pair: pair[1].record.ref):
        item = dep.record
        suffix = ".".join(item.ref.package_name.split(".")[2:])
        group = suffix or ("rtl" if has_rtl_inputs(item) else "packages")
        groups.setdefault(group, []).append(_entry(dep, scope))
    path = (output_dir or Path(project.recipe_folder) / ".vectra") / "inputs.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"inputs": groups}, sort_keys=False), encoding="utf-8")
    return path
