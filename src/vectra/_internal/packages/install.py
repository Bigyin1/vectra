"""Install one working recipe's dependencies for local tools."""

from copy import deepcopy
from pathlib import Path

import yaml  # type: ignore[import-untyped]

from ...api import PackageRecipe
from ..conan.graph import input_scope
from ..errors import InvalidPackage
from ..rtl.discovery import packaged_manifest
from .artifacts import _validate_packaged_name
from .catalog import Catalog
from .graph import Dependency
from .records import Record


def _file(record: Record, role: str, name: str, checked: set[Path]) -> str:
    path = record.files.get(name)
    if path is None:
        raise InvalidPackage(f"Missing artifact {role!r} from {record.ref}: {name}")
    if (record.is_editable or name in record.artifacts.external) and path not in checked:
        if not path.is_file():
            raise InvalidPackage(f"Missing artifact {role!r} from {record.ref}: {path}")
        checked.add(path)
    return str(path)


def _artifacts(dep: Dependency) -> dict[str, list[str]]:
    """Cached files were checked on materialization. Check local and NFS paths on use."""
    record = dep.record
    checked: set[Path] = set()

    artifacts = {}
    for role, selection in record.artifacts.selections().items():
        if isinstance(selection, str):
            _validate_packaged_name(selection)
            folder = dep.artifact_root / selection
            if not folder.is_dir():
                raise InvalidPackage(f"Missing directory {role!r} from {record.ref}: {folder}")
            artifacts[role] = [str(folder)]
        else:
            artifacts[role] = [_file(record, role, name, checked) for name in selection]
    return artifacts


def _entry(dep: Dependency) -> dict[str, object]:
    record = dep.record
    item: dict[str, object] = {
        "ref": str(record.ref),
        **record.ref.to_dict(),
        "pkg_types": list(record.pkg_types),
        "scope": input_scope(dep.requirement),
        "direct": dep.requirement.direct,
        "artifacts": _artifacts(dep),
    }
    if (manifest := packaged_manifest(record.files)) is not None:
        item["source"] = str(manifest.parent.resolve())
    elif (source := dep.source_directory()) is not None:
        item["source"] = str(source)
    if record.binary_ref:
        item["binary_ref"] = record.binary_ref
    return item


def install(
    catalog: Catalog, project: PackageRecipe, *, output_dir: Path | None = None, dev: bool = False
) -> Path:
    """List the project's inputs in Conan dependency order, grouped by declared type."""
    graph = catalog.installed_graph(project, dev=dev)
    directory = output_dir or Path(project.recipe_folder) / ".vectra"
    groups: dict[str, list[dict[str, object]]] = {}
    for dep in graph.inputs:
        entry = _entry(dep)
        for group in dep.record.pkg_types:
            # Keep each group self-contained without YAML aliases.
            groups.setdefault(group, []).append(deepcopy(entry))

    path = directory / "inputs.yaml"
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"inputs": groups}, sort_keys=False), encoding="utf-8")
    return path
