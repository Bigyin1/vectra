"""Read and materialize the dependencies resolved by Conan."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from ...api import PackageRecipe
from .. import PACKAGED_SOURCES_MANIFEST
from ..conan.graph import host_inputs, host_nodes, validate_graph
from ..conan.types import NativeGraph, NativeNode, NativePackage, resolved_options
from ..errors import InvalidPackage
from .recipe import StoredRecipe
from .records import Record, Ref
from .references import from_conan_reference

if TYPE_CHECKING:
    from .catalog import Catalog

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Dependency:
    package: NativePackage
    recipe: StoredRecipe
    record: Record

    @classmethod
    def load(cls, catalog: Catalog, node: NativeNode, *, installed: bool) -> Dependency:
        recipe = StoredRecipe.from_node(node)
        record = recipe.record
        if installed or recipe.is_editable:
            record = recipe.installed(
                node.conanfile, source_client=catalog._client if recipe.has_source else None
            )
        if (
            record.is_editable
            and record.source
            and record.source.is_relative_to(catalog._client.cache_directory)
        ):
            raise InvalidPackage("Working package sources point into package storage")
        return cls(node.conanfile, recipe, record)

    def source_directory(self) -> Path | None:
        """Prefer the installed RTL manifest over the recipe's source checkout."""
        record = self.record
        if "rtl" in record.pkg_types:
            manifest = record.files.get(PACKAGED_SOURCES_MANIFEST)
            if manifest is not None:
                return manifest.parent.resolve()
            if (
                record.is_editable
                and isinstance(self.package, PackageRecipe)
                and not self.package.track_sources
            ):
                return None
        if record.source is None:
            return None
        if record.is_editable:
            return record.source.resolve()
        return self.recipe.repository.recipe_directory(record.source)


class Graph:
    """Index installed inputs and RTL metadata in Conan host order."""

    def __init__(
        self,
        catalog: Catalog,
        native: NativeGraph,
        *,
        local: Ref | None = None,
        installed: bool = True,
    ) -> None:
        if local is None:
            validate_graph(native)
        self._dependencies: dict[str, Dependency] = {}
        self._local = local
        self._scopes: dict[Ref, str] = {}
        for scope, node in host_nodes(native):
            dep = Dependency.load(catalog, node, installed=installed)
            key = dep.record.ref._logical
            if key in self._dependencies:
                raise InvalidPackage(f"Conan selected multiple revisions for {key}")
            self._dependencies[key] = dep
            self._scopes[dep.record.ref] = scope

        if local is None:
            (direct,) = native.root.conanfile.dependencies.direct_host.values()
            self.root_ref = from_conan_reference(direct.ref.repr_notime())
            self._root = self.dependency(self.root_ref).package
        else:
            self.root_ref = local
            self._root = native.root.conanfile
        if log.isEnabledFor(logging.INFO):
            dependencies = [r for r in self.records if r.ref != self.root_ref]
            workspace = sum(r.is_editable for r in dependencies)
            log.info(
                "Conan dependencies for %s (workspace=%d, packaged=%d)",
                self.root_ref,
                workspace,
                len(dependencies) - workspace,
            )

    @property
    def record(self) -> Record:
        return self.info(self.root_ref)

    @cached_property
    def records(self) -> tuple[Record, ...]:
        return tuple(
            sorted((dep.record for dep in self._dependencies.values()), key=lambda r: r.ref)
        )

    def dependency(self, ref: Ref) -> Dependency:
        dep = self._dependencies.get(ref._logical)
        if dep is None:
            raise InvalidPackage(f"Unknown reference in dependency graph: {ref}")
        if ref.revision is not None and ref != dep.record.ref:
            raise InvalidPackage(f"Revision is not part of this graph: {ref}")
        return dep

    def info(self, ref: Ref) -> Record:
        return self.dependency(ref).record

    def loaded_recipe(self, ref: Ref) -> NativePackage:
        """Return the recipe instance from the selected Conan graph."""
        return self._root if ref == self.root_ref else self.dependency(ref).package

    def options(self, ref: Ref) -> dict[str, str]:
        """Read the selected configuration for the project or a dependency."""
        return resolved_options(self.loaded_recipe(ref))

    def dependencies(self, ref: Ref | None = None) -> tuple[Record, ...]:
        parent = self.root_ref if ref is None else ref
        inputs = host_inputs(
            self.loaded_recipe(parent), direct=True, public_only=parent != self._local
        )
        return tuple(
            sorted(
                (
                    self.info(from_conan_reference(item.ref.repr_notime()))
                    for item in inputs.values()
                ),
                key=lambda record: record.ref,
            )
        )

    def installation_inputs(self) -> Iterator[tuple[Dependency, str, bool]]:
        """Keep all direct inputs, following only public runtime edges below them."""
        direct = {record.ref for record in self.dependencies()}
        reachable = direct.copy()
        for ref in self.consumers_first:
            if ref in reachable:
                reachable.update(record.ref for record in self.dependencies(ref))
        for dep in self._dependencies.values():
            ref = dep.record.ref
            if ref in reachable:
                yield dep, self._scopes[ref], ref in direct

    @property
    def consumers_first(self) -> tuple[Ref, ...]:
        refs = (dep.record.ref for dep in reversed(self._dependencies.values()))
        return (self.root_ref, *(ref for ref in refs if ref != self.root_ref))
