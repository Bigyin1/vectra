"""Access a published or editable RTL component."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from vectra.api.errors import InvalidPackage
from vectra.api.package import GitSources, Interface
from vectra.api.records import JSON
from vectra_rtl._internal.model import BuildContext, RtlMetadata, SourceList, rtl_policy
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

        _, boundary = rtl_policy(metadata.get("rtl_kind"), metadata.get("macro_boundary"))
        config = read_rtl_metadata(metadata)
        if boundary and (config is None or config.top is None):
            raise InvalidPackage("An RTL macro boundary requires a published RTL top")

    @property
    def rtl_kind(self) -> str | None:
        from .filters import rtl_kind_of

        return rtl_kind_of(self)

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
        exclude_macros: bool = False,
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
            exclude_macros=exclude_macros,
            config=config,
            lockfile=lockfile,
        )
