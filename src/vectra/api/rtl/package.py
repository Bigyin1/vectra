"""Access a published or editable RTL component."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from ..._internal.rtl.model import BuildContext, RtlMetadata, SourceList
from ..errors import InvalidPackage
from ..records import ComponentKind, Record, Ref
from .sources import _DEFAULT_CONTEXT, _prepared_sources

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..catalog import Catalog
    from ..config import VectraConfig
    from ..recipes import ComponentRecipe


class RtlPackage:
    """Typed access to a published or editable RTL source package.

    Construct from a package record returned by the catalog. The package can provide
    a Git checkout or a compiled RTL model. Metadata is available before fetching files.
    """

    def __init__(self, record: Record) -> None:
        from ..._internal.rtl.metadata import has_rtl_inputs, read_rtl_metadata

        if not has_rtl_inputs(record):
            raise InvalidPackage(f"{record.ref} is not an RTL source package")
        self._record = record
        self._metadata = read_rtl_metadata(record.payload)

    @classmethod
    def _matches(cls, recipe: ComponentRecipe) -> bool:
        from ..recipes import RtlRecipe

        return isinstance(recipe, RtlRecipe) and (
            cls is RtlPackage or getattr(cls, "kind", None) == recipe.component_kind
        )

    @classmethod
    def _records(cls, graph: Graph, refs: tuple[Ref, ...]) -> tuple[Record, ...]:
        """Batch Git checkouts for RTL requests. Model views only need artifacts."""
        if cls is RtlPackage:
            return graph.get_with_sources(refs)
        return tuple(graph.artifact(ref) for ref in refs)

    @property
    def component_kind(self) -> ComponentKind | None:
        """The kind of the component that owns this RTL package."""
        return self._record.component_kind

    @property
    def ref(self) -> Ref:
        """The RTL package coordinates, including the resolved revision."""
        return self._record.ref

    @property
    def metadata(self) -> RtlMetadata | None:
        """The RTL configuration declared in the manifest, if present."""
        return self._metadata

    @property
    def source(self) -> Path | None:
        """Path to the checkout if the supplied record already has one."""
        return self._record.source

    @property
    def files(self) -> Mapping[str, Path]:
        """Local artifact paths when the supplied record includes fetched files."""
        return self._record.files

    def dependencies(
        self,
        catalog: Catalog,
        *,
        kind: ComponentKind,
        lockfile: Path | None = None,
    ) -> tuple[Record, ...]:
        """Get direct component requirements of this release that match a kind.

        Use a downstream stage's lockfile to keep resolution consistent with its
        upstream inputs. Only the matching packages' files are retrieved.
        """
        from ..._internal.packages.graph import Graph

        graph = Graph(catalog, self.ref, lockfile=lockfile)
        return tuple(
            graph.artifact(record.ref)
            for record in graph.dependencies()
            if record.component_kind is kind
        )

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
