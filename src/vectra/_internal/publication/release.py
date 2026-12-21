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
    from .hooks import ConanHooks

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
    """Export runtime edges, validated chain pins and private build history."""
    if editable := next((item for item in graph.records if item.is_editable), None):
        raise InvalidPackage(f"Publication cannot use editable input {editable.ref}")
    pins = tuple(graph.resolve_ref(ref) for ref in declared)
    if set(pins) != {item.ref for item in graph.dependencies()}:
        raise InvalidPackage("A package must publish its declared dependencies")
    for ref in pins:
        if ref.revision is None:
            raise InvalidPackage(f"Publication input {ref} needs an exact published revision")
    root = cast("ConanHooks", graph.loaded_recipe(graph.root_ref))
    graph._check_publication_binaries()
    record.upstream_pins = {pin.key: pin.schema_id for pin in root._pins}
    if record.upstream_pins:
        # Replay runtime options when computing the published package ID.
        record.export_options = graph._resolved.install_options
    _record_build_history(graph, record)
    return tuple(item.ref for item in graph.dependencies(scope="runtime"))


def _record_build_history(graph: Graph, record: PackageInput) -> None:
    inputs = graph.dependencies(scope="build")
    record.direct_build_inputs = tuple(sorted(graph._build_key(item.ref) for item in inputs))
    history = set(record.direct_build_inputs)
    for item in inputs:
        history.update(graph._build_history(item.ref))
    record.built_with = tuple(sorted(history))
