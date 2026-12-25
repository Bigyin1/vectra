"""Read and materialize the dependencies resolved by Conan."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from ...api import PackageRecipe
from .. import PACKAGED_SOURCES_MANIFEST
from ..conan.graph import host_inputs, host_nodes, validate_graph, validate_root
from ..conan.types import NativeGraph, NativePackage, NativeRequirement, resolved_options
from ..errors import InvalidPackage
from .recipe import artifact_root, read_node
from .records import Record, Ref
from .references import from_conan_reference
from .repository import Repository

if TYPE_CHECKING:
    from ..conan.client import ConanClient

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Dependency:
    """An input with its Conan requirement relative to the graph consumer."""

    package: NativePackage
    record: Record
    requirement: NativeRequirement

    @property
    def artifact_root(self) -> Path:
        return artifact_root(self.package, self.record)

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
        scm = (self.package.conan_data or {}).get("scm")
        return Repository.from_scm(scm).recipe_directory(record.source)


class Graph:
    """Index installed inputs and RTL metadata in Conan host order."""

    def __init__(
        self,
        client: ConanClient,
        native: NativeGraph,
        *,
        local: Ref | None = None,
        installed: bool = True,
    ) -> None:
        if local is None:
            validate_graph(native)
            (direct,) = native.root.conanfile.dependencies.direct_host.values()
            self.root_ref = from_conan_reference(direct.ref.repr_notime())
        else:
            validate_root(native, local)
            self.root_ref = local
        self._consumer = native.root.conanfile
        self._dependencies: dict[str, Dependency] = {}
        self._local = local
        for requirement, node in host_nodes(native):
            record = read_node(node, client, installed=installed)
            key = record.ref._logical
            if key in self._dependencies:
                raise InvalidPackage(f"Conan selected multiple revisions for {key}")
            self._dependencies[key] = Dependency(node.conanfile, record, requirement)

        if log.isEnabledFor(logging.INFO):
            workspace = sum(dep.record.is_editable for dep in self.inputs)
            log.info(
                "Conan dependencies for %s (workspace=%d, packaged=%d)",
                self.root_ref,
                workspace,
                len(self.inputs) - workspace,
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

    def _recipe(self, ref: Ref) -> NativePackage:
        """Return the recipe instance from the selected Conan graph."""
        return self._consumer if ref == self._local else self.dependency(ref).package

    def options(self, ref: Ref) -> dict[str, str]:
        """Read the selected configuration for the project or a dependency."""
        return resolved_options(self._recipe(ref))

    def dependencies(self, ref: Ref | None = None) -> tuple[Record, ...]:
        parent = self.root_ref if ref is None else ref
        inputs = host_inputs(self._recipe(parent), direct=True, public_only=parent != self._local)
        refs = (from_conan_reference(item.ref.repr_notime()) for item in inputs.values())
        return tuple(self.info(child) for child in sorted(refs))

    @cached_property
    def inputs(self) -> tuple[Dependency, ...]:
        """Conan already propagates visible inputs and orders providers before consumers."""
        return tuple(dep for dep in self._dependencies.values() if dep.record.ref != self.root_ref)

    @property
    def consumers_first(self) -> tuple[Ref, ...]:
        return (self.root_ref, *(dep.record.ref for dep in reversed(self.inputs)))
