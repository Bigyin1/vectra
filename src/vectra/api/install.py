"""Install one working recipe's dependencies for local tools."""

from pathlib import Path

import yaml  # type: ignore[import-untyped]

from .._internal.conan.graph import host_nodes
from .._internal.packages.graph import Dependency
from .._internal.rtl.metadata import has_rtl_inputs
from .catalog import Catalog
from .errors import InvalidPackage
from .recipes import PackageRecipe, RtlRecipe


def _entry(dep: Dependency) -> dict[str, object]:
    record = dep.record
    files = record.files
    roles = dep.roles() or {name: [name] for name in files}
    for names in roles.values():
        for name in names:
            if name not in files or not files[name].is_file():
                raise InvalidPackage(f"Missing artifact {name} from {record.ref}")
    item: dict[str, object] = {
        "ref": str(record.ref),
        "artifacts": {role: [str(files[n]) for n in names] for role, names in roles.items()},
    }
    if record.source is not None:
        item["source"] = str(dep.recipe_source_directory())
    if record.binary_ref:
        item["binary_ref"] = record.binary_ref
    return item


def install(
    catalog: Catalog, project: PackageRecipe, *, output_dir: Path | None = None
) -> Path | None:
    """Warm the RTL cache, or write a manifest of direct inputs for a general recipe."""
    graph = project._resolve(catalog, install=True)
    if isinstance(project, RtlRecipe):
        return None

    groups: dict[str, list[dict[str, object]]] = {}
    inputs = (
        Dependency.load(catalog, node, installed=True) for node in host_nodes(graph, direct=True)
    )
    for dep in sorted(inputs, key=lambda d: d.record.ref):
        item = dep.record
        suffix = ".".join(item.ref.package_name.split(".")[2:])
        group = suffix or ("rtl" if has_rtl_inputs(item) else "packages")
        groups.setdefault(group, []).append(_entry(dep))
    path = (output_dir or Path(project.recipe_folder) / ".vectra") / "inputs.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"inputs": groups}, sort_keys=False), encoding="utf-8")
    return path
