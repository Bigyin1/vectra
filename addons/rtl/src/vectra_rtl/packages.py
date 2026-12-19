"""Access a published or editable RTL component."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from vectra.api.errors import InvalidPackage
from vectra.api.package import GitSources, Package
from vectra.api.records import Record
from vectra_rtl._internal.model import BuildContext, RtlMetadata, SourceList
from vectra_rtl.sources import _DEFAULT_CONTEXT, _prepared_sources

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog
    from vectra.api.config import VectraConfig


class RtlPackage(Package):
    """Typed access to a published or editable RTL source package.

    Construct from a package record returned by the catalog. The package can provide
    a Git checkout or a compiled RTL model. Metadata is available before fetching files.
    """

    schema_version = "1.0"
    source = GitSources(optional=True)

    def __init__(self, record: Record) -> None:
        from vectra_rtl._internal.metadata import has_rtl_inputs, read_rtl_metadata, rtl_kind_of

        if not has_rtl_inputs(record) or rtl_kind_of(record) == "models":
            raise InvalidPackage(f"{record.ref} is not an RTL source package")
        super().__init__(record)
        self._metadata = read_rtl_metadata(record.payload)

    @property
    def component_kind(self) -> str | None:
        from ._internal.metadata import rtl_kind_of

        return rtl_kind_of(self._record)

    @property
    def metadata(self) -> RtlMetadata | None:
        """The RTL configuration declared in the manifest, if present."""
        return self._metadata

    def dependencies(
        self,
        catalog: Catalog,
        *,
        kind: str,
        lockfile: Path | None = None,
    ) -> tuple[Record, ...]:
        """Get direct component requirements of this release that match a kind.

        Use a downstream stage's lockfile to keep resolution consistent with its
        upstream inputs. Only the matching packages' files are retrieved.
        """
        from ._internal.metadata import check_rtl_schema, rtl_kind_of

        graph = catalog.resolve(self.ref, lockfile=lockfile)
        selected = [record for record in graph.dependencies() if rtl_kind_of(record) == kind]
        for record in selected:
            check_rtl_schema(graph, record)
        return tuple(graph.artifact(record.ref) for record in selected)

    def sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
        self,
        catalog: Catalog,
        module: str | None = None,
        *,
        target: str | None = None,
        context: BuildContext = _DEFAULT_CONTEXT,
        exclude_macros: bool = False,
        lockfile: Path | None = None,
        config: VectraConfig | None = None,
    ) -> SourceList:
        """Resolve this release's source list, optionally using the consumer's lockfile."""
        return _prepared_sources(
            catalog,
            self.ref,
            module,
            target,
            context=context,
            exclude_macros=exclude_macros,
            config=config,
            lockfile=lockfile,
        )
