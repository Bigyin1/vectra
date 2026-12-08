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
    """HDL paths and compiler options prepared for an EDA tool.

    ``files`` lists each dependency's sources before its consumers' sources.
    Within each component, SystemVerilog package providers precede their users.
    In single-unit mode, selected headers without packages come first in that block.
    ``incdirs`` contains the include search path, discovered from headers when
    the manifest leaves it unspecified. The tool elaborates the requested ``tops``.
    ``single_unit`` is the root project's compilation mode for the complete file list.
    ``package_files`` identifies the inputs that declare SystemVerilog packages.
    ``vlibs`` lists library files and directories for module lookup in tool order.
    """

    files: tuple[Path, ...]
    incdirs: tuple[Path, ...] = ()
    defines: tuple[str, ...] = ()
    macros: tuple[Ref, ...] = ()
    tops: tuple[str, ...] = ()
    single_unit: bool = False
    package_files: tuple[Path, ...] = ()
    vlibs: tuple[Path, ...] = ()


@dataclass(frozen=True)
class RtlMetadata:
    """Default RTL top and target names for release and simulation.

    A published hard macro or compiled memory fixes its top and release target
    to match its layout. The simulation target is for the component's own checks.
    """

    top: str | None = None
    release_target: str | None = None
    sim_target: str | None = None

    def __post_init__(self) -> None:
        for name, value in (
            ("top", self.top),
            ("release_target", self.release_target),
            ("sim_target", self.sim_target),
        ):
            if value is not None and (not isinstance(value, str) or not value):
                raise InvalidPackage(f"RTL {name} must be a non-empty string")

    @property
    def target(self) -> str | None:
        """Alias for the release target exposed by earlier versions."""
        return self.release_target


class RtlPackage:
    """Typed access to a published or editable RTL source package.

    Construct from a package record returned by the catalog. The package can provide
    a Git checkout or a compiled RTL model. Metadata is available before fetching files.
    """

    def __init__(self, record: Record) -> None:
        from .._internal.rtl.metadata import has_rtl_inputs, read_rtl_metadata

        if not has_rtl_inputs(record):
            raise InvalidPackage(f"{record.ref} is not an RTL source package")
        self._record = record
        self._metadata = read_rtl_metadata(record.payload)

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
        target: str | None = None,
        exclude_macros: bool = False,
        lockfile: Path | None = None,
    ) -> SourceList:
        """Resolve this release's source list, optionally using the consumer's lockfile."""
        from .._internal.dependency_graph import Graph
        from .._internal.rtl.inputs import resolve_sources

        graph = Graph(catalog, self.ref, lockfile=lockfile)
        return resolve_sources(graph, module, target, exclude_macros=exclude_macros)

    def physical_dependencies(
        self,
        catalog: Catalog,
        *,
        lockfile: Path | None = None,
        include_technology: bool = True,
    ) -> tuple[tuple[Ref, ...], tuple[Record, ...]]:
        """Resolve macro references and optionally fetch direct technology libraries.

        Macros are identified from metadata. The flow selects their physical
        results separately using the macro references and its stage coordinates.
        """
        from .._internal.dependency_graph import Graph
        from .._internal.rtl.inputs import macro_dependencies

        graph = Graph(catalog, self.ref, lockfile=lockfile)
        libraries = tuple(
            graph.artifact(record.ref)
            for record in graph.dependencies()
            if include_technology and record.component_kind is ComponentKind.TECHLIB
        )
        return macro_dependencies(graph), libraries


def source_list(
    catalog: Catalog,
    project: PackageRecipe | Ref,
    top: str | None = None,
    *,
    target: str | None = None,
    exclude_macros: bool = False,
) -> SourceList:
    """Generate the source list of a local recipe or published RTL package.

    Working recipes require their checked-in lockfile. The selected target
    defaults to the release target and controls the files and compiler options. An
    explicit top overrides the suggested tops and leaves the files intact.

    With ``exclude_macros``, macro branches contribute their exact references.
    Shared inputs reachable along another branch still contribute files.
    Published hard macros and compiled memories fix their top module and target.
    """
    from .._internal.dependency_graph import Graph
    from .._internal.rtl.inputs import resolve_sources

    if isinstance(project, Ref):
        return resolve_sources(Graph(catalog, project), top, target, exclude_macros=exclude_macros)
    return resolve_sources(
        project._resolve(catalog), top, target, exclude_macros=exclude_macros, recipe=project
    )


def testbench_sources(
    catalog: Catalog,
    project: RtlRecipe,
    module: str | None = None,
    *,
    target: str | None = None,
) -> dict[str, SourceList]:
    """Prepare one invocation per top, using the project's simulation target by default."""
    from .._internal.rtl.inputs import resolve_testbenches

    return resolve_testbenches(project._resolve(catalog), project, module, target)


__all__ = [
    "RtlMetadata",
    "RtlPackage",
    "SourceList",
    "source_list",
    "testbench_sources",
]
