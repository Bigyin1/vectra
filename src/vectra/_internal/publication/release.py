"""Prepare file outputs and publish them through a standalone Conan recipe."""

from __future__ import annotations

import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from ...api.errors import Conflict, InvalidPackage
from ...api.records import Record, Ref
from ..conan import registry
from ..conan.types import NativeGraph
from ..packages.recipe import StoredRecipe
from .hooks import INPUT_MODE
from .preparation import Publication, ReleaseInputs, publishing

if TYPE_CHECKING:
    from ...api.catalog import Catalog
    from ..packages.graph import Graph

log = logging.getLogger(__name__)


def publish(catalog: Catalog, publication: Publication, *, lockfile: Path) -> Record:
    remote = catalog._client.require_remote()
    log.info("Preparing %s for publication to %s", publication.ref, remote)
    log.debug(
        "Package %s has %d bundled files and %d pinned requirements",
        publication.ref,
        len(publication.files),
        len(publication.inputs.dependencies),
    )
    with (
        TemporaryDirectory(prefix="vectra-publish-") as temporary,
        publishing(publication, Path(temporary)),
    ):
        native = catalog._client.export_package(
            publication.write_recipe(Path(temporary)),
            lockfile=lockfile,
            output=Path(temporary),
        )
    expected = publication.inputs.package_id
    if expected and native.root.pref.package_id != expected:
        raise Conflict(f"Conan selected a different package ID for {publication.ref} during export")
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


def release_inputs(graph: Graph, declared: tuple[Ref, ...]) -> ReleaseInputs:
    """Check all release edges without downloading archives or starting a tool."""
    if editable := next((item for item in graph.records if item.is_editable), None):
        raise InvalidPackage(f"Publication cannot use editable input {editable.ref}")
    pins = tuple(graph.resolve_ref(ref) for ref in declared)
    if set(pins) != {item.ref for item in graph.dependencies()}:
        raise InvalidPackage("A package must publish its declared dependencies")
    for ref in pins:
        if ref.revision is None:
            raise InvalidPackage(f"Publication input {ref} needs an exact published revision")
    graph._check_publication_binaries()
    inputs = graph._declarations
    return ReleaseInputs(
        dependencies=pins,
        build=tuple(item.ref for item in graph.dependencies(scope="build")),
        input_options={
            str(ref): item.options
            for ref in pins
            if (item := inputs.get(ref.package_name)) and item.options
        },
        package_id=graph.package_id(graph.root_ref),
        package_id_mode=INPUT_MODE if inputs else None,
    )
