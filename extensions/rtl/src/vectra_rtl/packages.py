"""Access a published or editable RTL component."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from vectra.api.package import GitSources, Interface
from vectra.api.records import JSON
from vectra_rtl._internal.model import BuildContext, RtlMetadata, SourceList
from vectra_rtl.providers import DEFAULT_RESOLVER, RtlResolver
from vectra_rtl.sources import _DEFAULT_CONTEXT, _prepared_sources

if TYPE_CHECKING:
    from vectra.api.catalog import Catalog
    from vectra.api.config import VectraConfig


class RtlSources(Interface):
    """Typed access to a published or editable RTL source package.

    Construct from a package record returned by the catalog. The package can provide
    a Git checkout or a compiled RTL model. Metadata is available before fetching files.
    """

    id = "vectra.rtl"
    version = "1.0"
    source = GitSources(optional=True)

    @classmethod
    def validate_metadata(cls, metadata: Mapping[str, JSON]) -> None:
        from ._internal.metadata import read_rtl_metadata

        read_rtl_metadata(metadata)

    @property
    def metadata(self) -> RtlMetadata | None:
        """The RTL configuration declared in the manifest, if present."""
        from ._internal.metadata import read_rtl_metadata

        return read_rtl_metadata(self.payload)

    def sources(  # noqa: PLR0913 - Separate project, tool and graph inputs.
        self,
        catalog: Catalog,
        module: str | None = None,
        *,
        target: str | None = None,
        context: BuildContext = _DEFAULT_CONTEXT,
        resolver: RtlResolver = DEFAULT_RESOLVER,
        lockfile: Path | None = None,
        config: VectraConfig | None = None,
    ) -> SourceList:
        """Resolve this release's source list, optionally using the consumer's lockfile."""
        return _prepared_sources(
            catalog,
            self,
            module,
            target,
            context=context,
            resolver=resolver,
            config=config,
            lockfile=lockfile,
        )
