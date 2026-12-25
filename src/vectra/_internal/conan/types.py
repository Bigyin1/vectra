"""Internal typing for native Conan 2.35 objects.

These protocols describe existing Conan objects; they do not wrap or replace them.
Conan itself currently ships without typing metadata.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Protocol, TypedDict, cast

if TYPE_CHECKING:
    from conan.api.model import ListPattern, PkgReference, RecipeReference  # type: ignore[import-untyped]


class NativeReference(Protocol):
    name: str

    def repr_notime(self) -> str: ...


class NativeBinaryReference(Protocol):
    package_id: str

    def repr_notime(self) -> str: ...


class NativeConfiguration(Protocol):
    def dumps(self) -> str: ...


class NativeOptions(NativeConfiguration, Protocol):
    def serialize(self) -> Mapping[str, str | None]: ...


class NativeRequirement(Protocol):
    direct: bool
    visible: bool
    test: bool
    build: bool


class _RequirementData(TypedDict):
    build: bool
    require: str


class _Requirements(Protocol):
    def serialize(self) -> list[_RequirementData]: ...


class NativeDependencies(Protocol):
    host: NativeDependencies
    direct_host: NativeDependencies
    direct_build: NativeDependencies
    topological_sort: NativeDependencies

    def filter(self, require_filter: dict[str, bool]) -> NativeDependencies: ...
    def items(self) -> Iterable[tuple[NativeRequirement, NativePackage]]: ...
    def values(self) -> Iterable[NativePackage]: ...


class NativeFolders(Protocol):
    source: str | None
    source_folder: str | None


class NativePackage(Protocol):
    conan_data: Mapping[str, object] | None
    ref: NativeReference
    pref: NativeBinaryReference
    recipe_folder: str | None
    package_folder: str | None
    folders: NativeFolders
    dependencies: NativeDependencies
    requires: _Requirements
    context: str
    settings: NativeConfiguration
    options: NativeOptions


class NativeDependency(Protocol):
    node: NativeNode


class NativeNode(Protocol):
    transitive_deps: Mapping[NativeRequirement, NativeDependency]
    pref: NativeBinaryReference
    recipe: str
    ref: NativeReference | None
    conanfile: NativePackage


class NativeGraph(Protocol):
    root: NativeNode
    nodes: Sequence[NativeNode]
    options_conflicts: Mapping[str, Mapping[str, object]]

    def report_graph_error(self) -> None: ...


class _Commands(Protocol):
    def run(self, cmd: list[str], raise_on_errors: bool) -> object: ...


class _Remote(Protocol):
    name: str


class _Remotes(Protocol):
    def list(self, pattern: str | None = None) -> list[_Remote]: ...


class WorkspaceEntry(TypedDict):
    path: str


class _Workspace(Protocol):
    def packages(self) -> dict[NativeReference, WorkspaceEntry] | None: ...

    def enable(self, value: bool) -> None: ...

    def open(self, ref: str, remotes: list[_Remote], *, cwd: str, folder: str) -> str: ...


class _Local(Protocol):
    def editable_list(self) -> Mapping[NativeReference, object]: ...


class _Config(Protocol):
    def get(self, name: str, default: str) -> str: ...


class _PackageList(Protocol):
    def items(self) -> Iterable[tuple[NativeReference, Mapping[NativeBinaryReference, object]]]: ...


class _List(Protocol):
    def select(self, pattern: ListPattern, *, remote: _Remote | None) -> _PackageList: ...


class NativeProfiles(Protocol):
    def get_default_host(self) -> str: ...

    def get_default_build(self) -> str: ...


class _Cache(Protocol):
    def export_path(self, ref: RecipeReference) -> str: ...
    def source_path(self, ref: RecipeReference) -> str: ...

    def package_path(self, pref: PkgReference) -> str: ...


class NativeAPI(Protocol):
    cache: _Cache
    command: _Commands
    remotes: _Remotes
    workspace: _Workspace
    local: _Local
    config: _Config
    list: _List
    profiles: NativeProfiles

    home_folder: str


def declared_requirements(recipe: NativePackage) -> tuple[str, ...]:
    # Conan replaces instance.requires during resolution. The class retains the declaration.
    declared: str | tuple[str, ...] | None = getattr(type(recipe), "requires", None)
    if isinstance(declared, str):
        return (declared,)
    if declared is not None:
        return tuple(declared)
    # Vectra recipes declare their requirements via conan_data.
    return tuple(cast(Iterable[str], (recipe.conan_data or {}).get("requires", ())))


def resolved_options(package: NativePackage) -> dict[str, str]:
    """Read the package's own resolved option values from Conan 2.35."""
    return {
        name: value
        for name, value in package.options.serialize().items()
        if ":" not in name and value is not None
    }
