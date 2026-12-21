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

    schema_id = "vectra.rtl"
    schema_version = "1.0"
    source = GitSources(optional=True)

    def __init__(self, record: Record) -> None:
        from ._internal.metadata import read_rtl_metadata
        from .filters import has_rtl_inputs, rtl_kind_of

        if not has_rtl_inputs(record) or rtl_kind_of(record) == "models":
            raise InvalidPackage(f"{record.ref} is not an RTL source package")
        super().__init__(record)
        self._metadata = read_rtl_metadata(record.payload)

    @property
    def rtl_kind(self) -> str | None:
        from .filters import rtl_kind_of

        return rtl_kind_of(self._record)

    @property
    def metadata(self) -> RtlMetadata | None:
        """The RTL configuration declared in the manifest, if present."""
        return self._metadata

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
        readers: tuple[type[Package], ...] = (),
    ) -> SourceList:
        """Resolve this release's source list, optionally using the consumer's lockfile."""
        return _prepared_sources(
            catalog,
            self,
            module,
            target,
            context=context,
            exclude_macros=exclude_macros,
            config=config,
            readers=readers,
            lockfile=lockfile,
        )
