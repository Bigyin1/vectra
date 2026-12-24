"""Install one working recipe's dependencies for local tools."""

from copy import deepcopy
from pathlib import Path

import yaml  # type: ignore[import-untyped]

from ...api import PackageRecipe, RtlRecipe
from ..errors import InvalidPackage
from ..rtl.formats import file_list
from ..rtl.metadata import has_rtl_inputs
from ..rtl.model import RtlTarget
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


def _synth_list(graph: Graph, record: Record) -> str:
    from ..rtl.resolution.component import declared_sources
    from ..rtl.resolution.resolver import collect_sources

    root = declared_sources(graph, record, RtlTarget.SYNTH, is_root=True)
    return file_list(collect_sources(graph, record.ref, root))


def _entry(
    dep: Dependency, scope: str, synth_dir: Path | None, *, direct: bool
) -> dict[str, object]:
    record = dep.record
    artifacts = _artifacts(dep)
    if synth_dir is not None:
        if "synth_rtl" in artifacts:
            raise InvalidPackage(f"{record.ref} already declares an artifact named synth_rtl")
        artifacts["synth_rtl"] = [str(synth_dir)]
    item: dict[str, object] = {
        "ref": str(record.ref),
        **record.ref.to_dict(),
        "types": list(record.types),
        "scope": scope,
        "direct": direct,
        "artifacts": artifacts,
    }
    if record.source is not None:
        item["source"] = str(dep.recipe_source_directory())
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
    lists: dict[Path, str] = {}
    for dep, scope, direct in graph.installation_inputs():
        record = dep.record
        synth_dir = None
        if (
            direct
            and not isinstance(project, RtlRecipe)
            and has_rtl_inputs(record)
            and "hard-macro" in record.types
        ):
            synth_dir = directory.absolute() / "rtl" / record.ref.package_name
            lists[synth_dir] = _synth_list(graph, record)
        entry = _entry(dep, scope, synth_dir, direct=direct)
        for group in record.types:
            # Keep each group self-contained without YAML aliases.
            groups.setdefault(group, []).append(deepcopy(entry))

    for folder, text in lists.items():
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "sources.f").write_text(text, encoding="utf-8")
    path = directory / "inputs.yaml"
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"inputs": groups}, sort_keys=False), encoding="utf-8")
    return path
