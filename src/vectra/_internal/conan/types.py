"""Internal typing for native Conan 2.35 objects.

These protocols describe existing Conan objects; they do not wrap or replace them.
Conan itself currently ships without typing metadata.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Literal, Protocol, TypedDict

if TYPE_CHECKING:
    from conan.api.model import ListPattern, PkgReference  # type: ignore[import-untyped]

    from ...api.recipes import PackageRecipe


class NativeReference(Protocol):
    @property
    def name(self) -> str: ...

    def repr_notime(self) -> str: ...


class NativeBinaryReference(Protocol):
    @property
    def revision(self) -> str | None: ...

    @property
    def package_id(self) -> str: ...

    def repr_notime(self) -> str: ...


class NativeConfiguration(Protocol):
    def dumps(self) -> str: ...


class NativeOptions(NativeConfiguration, Protocol):
    def serialize(self) -> Mapping[str, str | None]: ...


class NativeDependencies(Protocol):
    @property
    def host(self) -> NativeDependencies: ...

    @property
    def direct_host(self) -> NativeDependencies: ...

    @property
    def build(self) -> NativeDependencies: ...

    @property
    def topological_sort(self) -> NativeDependencies: ...

    def values(self) -> Iterable[NativePackage]: ...

    def __getitem__(self, name: str) -> NativePackage: ...


class NativeFolders(Protocol):
    @property
    def source(self) -> str | None: ...

    @property
    def source_folder(self) -> str | None: ...


class _Conf(Protocol):
    def define(self, name: str, value: bool) -> None: ...


class NativePackage(Protocol):
    @property
    def conf(self) -> _Conf: ...

    @property
    def conan_data(self) -> Mapping[str, object] | None: ...

    @property
    def ref(self) -> NativeReference: ...

    @property
    def pref(self) -> NativeBinaryReference: ...

    @property
    def recipe_folder(self) -> str | None: ...

    @property
    def package_folder(self) -> str | None: ...

    @property
    def folders(self) -> NativeFolders: ...

    @property
    def dependencies(self) -> NativeDependencies: ...

    @property
    def context(self) -> str: ...

    @property
    def settings(self) -> NativeConfiguration: ...

    @property
    def options(self) -> NativeOptions: ...


class NativeNode(Protocol):
    @property
    def pref(self) -> NativeBinaryReference: ...

    @property
    def recipe(self) -> str: ...

    @property
    def binary(self) -> str | None: ...

    @property
    def ref(self) -> NativeReference | None: ...

    @property
    def conanfile(self) -> NativePackage: ...


class NativeGraph(Protocol):
    @property
    def root(self) -> NativeNode: ...

    @property
    def nodes(self) -> Sequence[NativeNode]: ...

    @property
    def options_conflicts(self) -> Mapping[str, Mapping[str, object]]: ...

    def ordered_iterate(self) -> Iterable[NativeNode]: ...

    def report_graph_error(self) -> None: ...


class _Commands(Protocol):
    def run(self, cmd: list[str], raise_on_errors: bool) -> object: ...


class _Remote(Protocol):
    name: str


class _Remotes(Protocol):
    def list(self, pattern: str | None = None) -> list[_Remote]: ...


class WorkspaceEntry(TypedDict):
    path: str
    conanfile: NativePackage


class _Workspace(Protocol):
    _folder: str | None
    packages: Callable[[], dict[NativeReference, WorkspaceEntry] | None]

    def enable(self, value: bool) -> None: ...

    def open(self, ref: str, remotes: list[_Remote], *, cwd: str, folder: str) -> str: ...


class _Local(Protocol):
    def inspect(self, path: str, *, remotes: list[_Remote], lockfile: None) -> NativePackage: ...

    def editable_list(self) -> Mapping[NativeReference, object]: ...


class _Config(Protocol):
    def get(self, name: str, default: str) -> str: ...


class _PackageList(Protocol):
    def items(self) -> Iterable[tuple[NativeReference, Mapping[NativeBinaryReference, object]]]: ...


class _List(Protocol):
    def package_revisions(
        self, pref: PkgReference, *, remote: _Remote | None
    ) -> Iterable[NativeBinaryReference]: ...

    def select(self, pattern: ListPattern, *, remote: _Remote | None) -> _PackageList: ...


class NativeProfiles(Protocol):
    def get_default_host(self) -> str: ...

    def get_default_build(self) -> str: ...


class _Installer(Protocol):
    def install_sources(self, graph: NativeGraph, remotes: list[_Remote]) -> None: ...


class _Downloader(Protocol):
    def package(self, pref: NativeBinaryReference, remote: _Remote) -> bool: ...


class _Cache(Protocol):
    def package_path(self, pref: NativeBinaryReference) -> str: ...


class NativeAPI(Protocol):
    install: _Installer
    download: _Downloader
    cache: _Cache
    command: _Commands
    remotes: _Remotes
    workspace: _Workspace
    local: _Local
    config: _Config
    list: _List
    profiles: NativeProfiles

    @property
    def home_folder(self) -> str: ...


InputScope = Literal["runtime", "build", "dev"]


def project_recipe(package: NativePackage) -> PackageRecipe | None:
    """Only authored Vectra recipes own local input declarations and hooks."""
    from ...api.recipes import PackageRecipe

    return package if isinstance(package, PackageRecipe) else None


def is_editable(node: NativeNode) -> bool:
    return node.recipe == "Editable"


def missing_binary(node: NativeNode) -> bool:
    return node.binary == "Missing"


def declared_requirements(recipe: NativePackage) -> tuple[str, ...]:
    project = project_recipe(recipe)
    if project and project._inputs:
        return tuple(
            item.ref for item in project._inputs.values() if item._active(root=True, dev=False)
        )
    data = recipe.conan_data
    if data and "vectra" in data and "requires" in data:
        from ..publication.binary import requirement_refs

        return requirement_refs(data)
    # Conan replaces instance.requires during resolution. The class retains the declaration.
    value = getattr(type(recipe), "requires", None)
    return (value,) if isinstance(value, str) else tuple(value or ())


def resolved_options(package: NativePackage) -> dict[str, str]:
    """Read the package's own resolved option values from Conan 2.35."""
    return {
        name: value
        for name, value in package.options.serialize().items()
        if ":" not in name and value is not None
    }
