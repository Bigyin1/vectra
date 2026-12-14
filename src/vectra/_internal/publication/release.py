"""Prepare file outputs and publish them through the authored Conan recipe."""

from __future__ import annotations

import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from ...api.errors import Conflict, InvalidPackage
from ...api.records import (
    Record,
    Ref,
)
from ..conan import registry
from ..conan.types import NativeGraph
from ..packages.recipe import StoredRecipe
from .inputs import PackageInput, Publication, _prepare, publishing

if TYPE_CHECKING:
    from ...api.catalog import Catalog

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
    publication = Publication(
        recipe_file.resolve(), _prepare(record), tuple(map(str, dependencies))
    )
    log.debug(
        "Package %s has %d bundled files, %d external files, and %d pinned requirements",
        record.ref,
        len(publication.files),
        len(record.external_names),
        len(publication.requirements),
    )
    with publishing(publication), TemporaryDirectory(prefix="vectra-publish-") as temporary:
        native = catalog._client.export_package(
            publication.recipe_file, lockfile=lockfile, output=Path(temporary)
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
    revisions = registry.list_packages(client, f"{logical_ref}#*")
    accepted = (
        registry.list_packages(client, f"{pinned}:{native.root.pref.package_id}#*").get(pinned, ())
        if pinned in revisions
        else ()
    )
    other_recipe_exists = bool(revisions.keys() - {pinned}) and not installed._is_rtl_primary
    if other_recipe_exists or (accepted and accepted != (binary,)):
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
