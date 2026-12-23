"""Install one working recipe's dependencies for local tools."""

from pathlib import Path

import yaml  # type: ignore[import-untyped]

from .._internal.packages.graph import Graph
from .._internal.rtl.metadata import has_rtl_inputs
from .._internal.rtl.resolution.targets import rtl_dependencies
from .catalog import Catalog
from .errors import InvalidPackage
from .recipes import PackageRecipe, RtlRecipe
from .records import Record


def _entry(graph: Graph, record: Record) -> dict[str, object]:
    files = record.files
    roles = graph.roles(record.ref) or {name: [name] for name in files}
    for names in roles.values():
        for name in names:
            if name not in files or not files[name].is_file():
                raise InvalidPackage(f"Missing artifact {name} from {record.ref}")
    item: dict[str, object] = {
        "ref": str(record.ref),
        "artifacts": {role: [str(files[n]) for n in names] for role, names in roles.items()},
    }
    if record.source is not None:
        item["source"] = str(graph.recipe_source_directory(record))
    if record.binary_ref:
        item["binary_ref"] = record.binary_ref
    return item


def install(
    catalog: Catalog, project: PackageRecipe, *, output_dir: Path | None = None
) -> Path | None:
    """Warm the RTL cache, or write a manifest of direct inputs for a general recipe."""
    graph = project._resolve(catalog)
    direct = tuple(item.ref for item in graph.dependencies())
    if isinstance(project, RtlRecipe):
        rtl, _ = rtl_dependencies(graph, exclude_macros=False)
        graph.get_with_sources((*direct, *(record.ref for record in rtl)))
        return None

    groups: dict[str, list[dict[str, object]]] = {}
    checkouts = {
        item.ref: item
        for item in graph.get_with_sources(
            tuple(ref for ref in direct if graph.info(ref).has_source)
        )
    }
    for ref in direct:
        item = checkouts.get(ref) or graph.artifact(ref)
        suffix = ".".join(item.ref.package_name.split(".")[2:])
        group = suffix or ("rtl" if has_rtl_inputs(item) else "packages")
        groups.setdefault(group, []).append(_entry(graph, item))
    path = (output_dir or Path(project.recipe_folder) / ".vectra") / "inputs.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"inputs": groups}, sort_keys=False), encoding="utf-8")
    return path
