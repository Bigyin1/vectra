"""Install one working recipe's dependencies for local tools."""

from pathlib import Path

import yaml  # type: ignore[import-untyped]

from ...api import ComponentKind, PackageRecipe, RtlRecipe
from ..conan.graph import host_nodes
from ..conan.types import NativeNode
from ..errors import InvalidPackage
from ..rtl.formats import file_list
from ..rtl.metadata import has_rtl_inputs
from ..rtl.model import RtlTarget
from .catalog import Catalog
from .graph import Dependency, Graph
from .records import Record
from .references import from_conan_reference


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


def _is_macro(node: NativeNode) -> bool:
    recipe = node.conanfile
    return isinstance(recipe, RtlRecipe) and recipe.component_kind is ComponentKind.HARD_MACRO


def _synth_list(graph: Graph, record: Record) -> str:
    from ..rtl.resolution.component import declared_sources
    from ..rtl.resolution.resolver import collect_sources

    root = declared_sources(graph, record, RtlTarget.SYNTH, is_root=True)
    return file_list(collect_sources(graph, record.ref, root))


def _group(record: Record) -> str:
    suffix = ".".join(record.ref.package_name.split(".")[2:])
    return suffix or ("rtl" if has_rtl_inputs(record) else "packages")


def _entry(dep: Dependency, scope: str, synth_dir: Path | None) -> dict[str, object]:
    record = dep.record
    artifacts = _artifacts(dep)
    if synth_dir is not None:
        if "synth_rtl" in artifacts:
            raise InvalidPackage(f"{record.ref} already declares an artifact named synth_rtl")
        artifacts["synth_rtl"] = [str(synth_dir)]
    item: dict[str, object] = {
        "ref": str(record.ref),
        **record.ref.to_dict(),
        "scope": scope,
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
    """Install dependencies and list direct inputs for the project's tools."""
    native = catalog.resolve(project, install=True, dev=dev)
    directory = output_dir or Path(project.recipe_folder) / ".vectra"
    direct = [
        (from_conan_reference(node.conanfile.ref.repr_notime()), scope, node)
        for scope, node in host_nodes(native, direct=True)
    ]
    graph = None
    if not isinstance(project, RtlRecipe) and any(_is_macro(node) for _, _, node in direct):
        graph = Graph(catalog, native, local=project._package_ref)

    groups: dict[str, list[dict[str, object]]] = {}
    lists: dict[Path, str] = {}
    for ref, scope, node in sorted(direct, key=lambda item: item[0]):
        dep = (
            graph.dependency(ref)
            if graph is not None
            else Dependency.load(catalog, node, installed=True)
        )
        synth_dir = None
        if graph is not None and _is_macro(node):
            synth_dir = directory.absolute() / "rtl" / ref.package_name
            lists[synth_dir] = _synth_list(graph, dep.record)
        groups.setdefault(_group(dep.record), []).append(_entry(dep, scope, synth_dir))

    for folder, text in lists.items():
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "sources.f").write_text(text, encoding="utf-8")
    path = directory / "inputs.yaml"
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"inputs": groups}, sort_keys=False), encoding="utf-8")
    return path
