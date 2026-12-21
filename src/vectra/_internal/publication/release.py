"""Prepare file outputs and publish them through a standalone Conan recipe."""

from __future__ import annotations

import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, cast

from ...api.errors import Conflict, InvalidPackage
from ...api.records import Record, Ref
from ..conan import registry
from ..conan.types import NativeGraph
from ..packages.recipe import StoredRecipe
from .preparation import PackageInput, Publication, publishing

if TYPE_CHECKING:
    from ...api.catalog import Catalog
    from ..packages.graph import Graph

log = logging.getLogger(__name__)


def publish(
    catalog: Catalog,
    recipe_file: Path,
    record: PackageInput,
    *,
    dependencies: tuple[Ref, ...],
    lockfile: Path,
) -> Record:
    remote = catalog._client.require_remote()
    log.info("Preparing %s for publication to %s", record.ref, remote)
    publication = Publication(recipe_file, record, dependencies)
    log.debug(
        "Package %s has %d bundled files, %d external files, and %d pinned requirements",
        record.ref,
        len(publication.files),
        len(record.external_names),
        len(publication.requirements),
    )
    with publishing(publication), TemporaryDirectory(prefix="vectra-publish-") as temporary:
        native = catalog._client.export_package(
            publication.write_recipe(Path(temporary)),
            lockfile=lockfile,
            output=Path(temporary),
            options=record.export_options,
        )
    return _upload(catalog, native)


def _upload(catalog: Catalog, native: NativeGraph) -> Record:
    client = catalog._client
    reference = native.root.ref
    if reference is None:
        raise InvalidPackage("Conan did not return the exported recipe reference")
    pinned = reference.repr_notime()
    stored = StoredRecipe(client.cache_path(pinned), reference=pinned)
    installed = stored.installed(native.root.conanfile, with_sources=False)
    binary = native.root.pref.repr_notime()
    logical_ref = installed.ref.without_revision()
    accepted = registry.binary_revisions(client, binary)
    if accepted and accepted != (binary,):
        # Preserve a binary that was already published, including when inspecting an old registry.
        if binary not in accepted:
            client.run("remove", binary, "--confirm")
        raise Conflict(f"A different release is already published for {logical_ref}")
    if accepted:
        log.info("Using the already published package %s", logical_ref)
    else:
        log.debug("Uploading Conan binary %s", binary)
        client.upload(binary)
        log.info("Published %s to %s", logical_ref, client.remote)
    return installed


def pin_dependencies(
    graph: Graph, declared: tuple[Ref, ...], record: PackageInput
) -> tuple[Ref, ...]:
    """Export runtime edges, shared pins and the history of private build inputs."""
    if editable := next((item for item in graph.records if item.is_editable), None):
        raise InvalidPackage(f"Publication cannot use editable input {editable.ref}")
    pins = tuple(graph.resolve_ref(ref) for ref in declared)
    if set(pins) != {item.ref for item in graph.dependencies()}:
        raise InvalidPackage("A package must publish its declared dependencies")
    for ref in pins:
        if ref.revision is None:
            raise InvalidPackage(f"Publication input {ref} needs an exact published revision")
    record.propagated = _shared_inputs(graph, pins)
    if record.propagated:
        # A private producer may have selected options that disappear with its edge.
        record.export_options = graph._resolved.install_options
    record.built_with = _build_history(graph)
    return tuple(item.ref for item in graph.dependencies(scope="runtime"))


def _build_history(graph: Graph) -> tuple[str, ...]:
    history: set[str] = set()
    for item in graph.dependencies(scope="build"):
        history.add(graph._build_key(item.ref))
        history.update(graph._build_history(item.ref))
    return tuple(sorted(history))


def _shared_inputs(graph: Graph, pins: tuple[Ref, ...]) -> tuple[str, ...]:
    """Carry selected constraints across a private build edge without its entire graph."""
    inputs = getattr(graph.loaded_recipe(graph.root_ref), "_inputs", {})
    shared = {
        str(ref)
        for ref in pins
        if ref.package_name in inputs and inputs[ref.package_name].propagate
    }
    for ref in pins:
        data = graph.loaded_recipe(ref).conan_data or {}
        shared.update(cast(list[str], data.get("propagated", ())))
    return tuple(sorted(shared))
