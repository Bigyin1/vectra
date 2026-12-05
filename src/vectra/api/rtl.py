"""Build ordered RTL source lists from local declarations and resolved components."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .errors import InvalidPackage
from .records import ComponentKind, Record, Ref

if TYPE_CHECKING:
    from .catalog import Catalog
    from .recipes import PackageRecipe, RtlRecipe


@dataclass(frozen=True)
class SourceList:
    """Ordered HDL paths and compiler options for one selected top.

    Pass ``files`` to the tool or write the tool's preferred file list format.
    Use the accompanying ``incdirs`` and ``defines`` for the same configuration.
    """

    files: tuple[Path, ...]
    incdirs: tuple[Path, ...] = ()
    defines: tuple[str, ...] = ()
    macros: tuple[Ref, ...] = ()


RtlKind = ComponentKind


@dataclass(frozen=True)
class RtlMetadata:
    """RTL package kind, default top module, and variant.

    A published hard macro or compiled memory fixes its top and variant to match its layout.
    A local recipe or a soft IP package allows callers to choose them per source list.
    """

    kind: ComponentKind
    top: str | None = None
    variant: str | None = None


class RtlPackage:
    """Typed access to a published or editable RTL source package.

    Construct from a package record returned by the catalog. The package can provide
    a Git checkout or a compiled RTL model. Metadata is available before fetching files.
    """

    def __init__(self, record: Record) -> None:
        from .._internal.rtl import RtlConfiguration, is_packaged_rtl

        git_rtl = record.ref.team in (None, "rtl") and record.has_source
        if not (git_rtl or is_packaged_rtl(record)):
            raise InvalidPackage(f"{record.ref} is not an RTL source package")
        self._record = record
        config = RtlConfiguration.from_payload(record.payload)
        self._metadata = (
            RtlMetadata(RtlKind(config.kind), config.top, config.variant)
            if config is not None
            else None
        )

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
        from .._internal.dependency_graph import Graph

        graph = Graph(catalog, self.ref, lockfile=lockfile)
        return tuple(
            graph.artifact(record.ref)
            for record in graph.dependencies()
            if record.component_kind is kind
        )

    def sources(
        self,
        catalog: Catalog,
        module: str | None = None,
        *,
        variant: str | None = None,
        exclude_macros: bool = False,
        lockfile: Path | None = None,
    ) -> SourceList:
        """Resolve this release's source list, optionally using the consumer's lockfile."""
        from .._internal.dependency_graph import Graph
        from .._internal.rtl_sources import SourceLists

        graph = Graph(catalog, self.ref, lockfile=lockfile)
        return SourceLists(graph).build(module, variant, exclude_macros=exclude_macros)


def source_list(
    catalog: Catalog,
    project: PackageRecipe | Ref,
    top: str | None = None,
    *,
    variant: str | None = None,
    exclude_macros: bool = False,
) -> SourceList:
    """Generate the source list of a local recipe or published RTL package.

    Working recipes require their checked-in lockfile. With ``exclude_macros``,
    macro branches stop at their RTL package; shared modules reachable along other
    paths still contribute files. ``SourceList.macros`` gives their exact references.
    Published hard macros and compiled memories fix their top module and variant.
    Each resolved component uses one variant across the source list.
    """
    from .._internal.dependency_graph import Graph
    from .._internal.rtl_sources import SourceLists

    graph = Graph(catalog, project) if isinstance(project, Ref) else project._resolve(catalog)
    return SourceLists(graph).build(top, variant, exclude_macros=exclude_macros)


def testbench_sources(
    catalog: Catalog,
    project: RtlRecipe,
    module: str | None = None,
    *,
    variant: str | None = None,
) -> dict[str, SourceList]:
    """Resolve the requested testbench or every name declared in sources.yaml."""
    from .._internal.rtl_sources import SourceLists

    resolver = SourceLists(project._resolve(catalog))
    names = resolver.testbenches()
    if module is not None:
        if module not in names:
            raise InvalidPackage(f"Unknown testbench {module!r} in {project.name}")
        names = (module,)
    if not names:
        raise InvalidPackage(f"No testbenches declared in {project.name}")
    return {name: resolver.build(name, variant, exclude_macros=False) for name in names}


def macro_artifacts(
    catalog: Catalog, sources: SourceList, artifact_type: str
) -> tuple[Record, ...]:
    """Fetch one artifact package per macro in the source list.

    Match the artifact type and exact primary reference. A compiled memory can
    supply the requested type directly from its primary package.
    Packaged files are downloaded individually. Paths to packaged and external
    files, including NFS paths, are available through Record.files.
    """
    from .._internal.rtl_sources import resolve_macro_artifacts

    return resolve_macro_artifacts(catalog, sources, artifact_type)


__all__ = [
    "RtlKind",
    "RtlMetadata",
    "RtlPackage",
    "SourceList",
    "macro_artifacts",
    "source_list",
    "testbench_sources",
]
