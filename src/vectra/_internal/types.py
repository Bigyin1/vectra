"""Internal typing for native Conan 2.35 objects.

These protocols describe existing Conan objects; they do not wrap or replace them.
Conan itself currently ships without typing metadata.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Protocol, cast


class NativeReference(Protocol):
    @property
    def name(self) -> str: ...

    def repr_notime(self) -> str: ...


class NativeBinaryReference(Protocol):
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


class NativePackage(Protocol):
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

    def report_graph_error(self) -> None: ...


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
