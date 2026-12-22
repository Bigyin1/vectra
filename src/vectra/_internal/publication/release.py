"""Prepare file outputs and publish them through a standalone Conan recipe."""

from __future__ import annotations

import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from ...api.errors import Conflict, InvalidPackage
from ...api.records import Record, Ref
from ..conan import registry
from ..conan.metadata import cache_publication, documents, restore_metadata
from ..conan.types import NativeGraph, resolved_options
from ..packages.history import BuildInput, History
from ..packages.recipe import StoredRecipe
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
            options=publication.inputs.options,
        )
    return _upload(catalog, native, publication)


def _upload(catalog: Catalog, native: NativeGraph, publication: Publication) -> Record:
    client = catalog._client
    reference = native.root.ref
    if reference is None:
        raise InvalidPackage("Conan did not return the exported recipe reference")
    pinned = reference.repr_notime()
    _check_export(native, publication.inputs)
    docs = publication.documents
    stored = StoredRecipe(client.cache_path(pinned), reference=pinned, documents=docs)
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
        existing = documents(client, binary, refresh=True)
        if existing != docs:
            restore_metadata(client, binary, existing)
            raise Conflict(f"Different metadata already published for {binary}")
        log.info("Using the already published package %s", logical_ref)
    else:
        log.debug("Uploading Conan binary %s", binary)
        client.upload(binary)
        cache_publication(client, binary, docs)
        log.info("Published %s to %s", logical_ref, client.remote)
    return installed


def _check_export(native: NativeGraph, inputs: ReleaseInputs) -> None:
    root = native.root.conanfile
    if resolved_options(root) != inputs.history.options:
        raise Conflict("Exported Conan options differ from the prepared configuration")
    if inputs.package_id and native.root.pref.package_id != inputs.package_id:
        raise Conflict(
            f"Exported Conan package ID {native.root.pref.package_id} differs from "
            f"the prepared configuration {inputs.package_id}. Check input options."
        )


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
    selections = graph._selected_pins()
    graph._check_publication_binaries()
    history = History(
        options=graph.options(graph.root_ref),
        pins=tuple(item.pin for item in selections),
        pin_sources={item.pin.ref.package_name: item.steps for item in selections},
        build_inputs=_build_inputs(graph),
    )
    runtime = tuple(item.ref for item in graph.dependencies(scope="runtime"))
    build = tuple(item.ref for item in graph.dependencies(scope="build"))
    direct = runtime + build
    declarations = graph._declarations
    return ReleaseInputs(
        dependencies=runtime,
        build=build,
        history=history,
        input_options={
            str(ref): item.options
            for ref in direct
            if (item := declarations.get(ref.package_name)) and item.options
        },
        package_id=graph.package_id(graph.root_ref),
        options=tuple(
            f"{graph.root_ref.package_name}/*:{key}={value}"
            for key, value in history.options.items()
        ),
    )


def _build_inputs(graph: Graph) -> tuple[BuildInput, ...]:
    direct = graph.dependencies(scope="build")
    ancestors = {
        (item.ref, item.package_id)
        for parent in direct
        for item in graph._history(parent.ref).build_inputs
    }
    parents = {(item.ref, graph.package_id(item.ref)) for item in direct}
    return tuple(
        BuildInput(ref=ref, package_id=package_id, direct=(ref, package_id) in parents)
        for ref, package_id in sorted(ancestors | parents)
    )
