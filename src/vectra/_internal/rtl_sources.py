"""Select RTL inputs from a Conan graph and let Astli order the reachable files."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from ..api.errors import Conflict, InvalidPackage, NotFound
from ..api.query import SearchQuery
from ..api.records import LocalRecord, Record, Ref
from ..api.rtl import SourceList
from .astli import ordered_files
from .dependency_graph import Graph
from .rtl import PACKAGED_SOURCES_MANIFEST, RtlConfiguration, is_packaged_rtl
from .rtl_manifest import HDL_SUFFIXES, Sources, include_dirs, source_files

if TYPE_CHECKING:
    from ..api.catalog import Catalog

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")


def resolve_macro_artifacts(
    catalog: Catalog, sources: SourceList, artifact_type: str
) -> tuple[Record, ...]:
    return tuple(_macro_artifact(catalog, macro, artifact_type) for macro in sources.macros)


def _macro_artifact(catalog: Catalog, macro: Ref, artifact_type: str) -> Record:
    if catalog.info(macro).component_kind is not None:
        return catalog.get_result(macro, artifact_type)

    return _legacy_macro_artifact(catalog, macro, artifact_type)


def _legacy_macro_artifact(catalog: Catalog, macro: Ref, artifact_type: str) -> Record:
    query = SearchQuery.for_component(macro, type=artifact_type, version=macro.version)
    compatible = []
    for candidate in catalog.search_refs(query, all_revisions=True):
        if candidate == macro:
            continue
        graph = Graph(catalog, candidate)
        if any(record.ref == macro for record in graph.records):
            compatible.append(graph)
    if not compatible:
        raise NotFound(f"No {artifact_type!r} artifact for RTL macro {macro}")
    if len(compatible) > 1:
        raise Conflict(f"Multiple {artifact_type!r} artifacts for RTL macro {macro}")
    return compatible[0].artifact()


@dataclass(frozen=True)
class _Component:
    root: Path
    manifest: Sources
    models: tuple[Path, ...] = ()


def _packaged_component(record: LocalRecord | Record) -> _Component:
    if manifest := record.files.get(PACKAGED_SOURCES_MANIFEST):
        root = manifest.parent.resolve()
        return _Component(root, Sources.load(root, manifest_path=manifest))
    models = tuple(
        path.resolve()
        for name, path in record.files.items()
        if name.startswith("rtl/") and path.suffix.lower() in HDL_SUFFIXES
    )
    if not models:
        raise InvalidPackage(f"RTL component {record.ref} has no models under rtl/")
    if missing := next((path for path in models if not path.is_file()), None):
        raise InvalidPackage(f"Missing RTL model {missing} for {record.ref}")
    return _Component(models[0].parent, Sources(), models)


@dataclass
class _Candidates:
    files: dict[Path, None] = field(default_factory=dict)
    incdirs: dict[Path, None] = field(default_factory=dict)
    defines: dict[str, tuple[str, Ref]] = field(default_factory=dict)
    owners: dict[Path, Ref] = field(default_factory=dict)
    stubs: set[Path] = field(default_factory=set)

    def add_defines(self, defines: list[str], ref: Ref) -> None:
        for define in defines:
            name, separator, value = define.partition("=")
            previous, owner = self.defines.setdefault(name, (define, ref))
            _, previous_separator, previous_value = previous.partition("=")
            if (previous_value if previous_separator else "1") != (value if separator else "1"):
                raise InvalidPackage(
                    f"Different definitions of {name}: {previous} ({owner}), {define} ({ref})"
                )

    def add_stub(self, directory: Path, ref: Ref, top: str | None) -> None:
        # `files` follows symbols without checking ports. An empty module is
        # returned when reached, unlike an extern declaration, which Astli drops.
        if top is None or _IDENTIFIER.fullmatch(top) is None:
            raise InvalidPackage(f"Hard macro {ref} requires a simple RTL top for exclusion")
        path = directory / f"macro-{len(self.stubs)}.sv"
        path.write_text(f"module {top}; endmodule\n", encoding="utf-8")
        self.files[path] = None
        self.owners[path] = ref
        self.stubs.add(path)

    def source_list(self, directory: Path, top: str) -> SourceList:
        defines = tuple(value for value, _ in self.defines.values())
        incdirs = tuple(self.incdirs)
        candidates = tuple(self.files)
        ordered = ordered_files(directory, candidates, top=top, defines=defines, incdirs=incdirs)
        files = tuple(path for path in ordered if path not in self.stubs)
        macros = tuple(dict.fromkeys(self.owners[path] for path in ordered if path in self.owners))
        return SourceList(files=files, incdirs=incdirs, defines=defines, macros=macros)


@dataclass(frozen=True)
class _VariantRequest:
    name: str
    parent: Ref


class SourceLists:
    """Prepare one or more source lists using the package graph already resolved by Conan."""

    def __init__(self, graph: Graph) -> None:
        self.graph = graph
        self.components: dict[Ref, _Component] = {}

    def testbenches(self) -> tuple[str, ...]:
        return tuple(sorted(set(self._component(self.graph.record).manifest.testbenches)))

    def build(self, top: str | None, variant: str | None, *, exclude_macros: bool) -> SourceList:
        root = self.graph.record
        configuration = RtlConfiguration.from_payload(root.payload)
        selected = top
        if selected is None and configuration is not None:
            selected = configuration.top
        if selected is None:
            raise InvalidPackage(f"Select an RTL top module for {root.ref}")
        if (
            isinstance(root, Record)
            and configuration
            and configuration.is_macro
            and selected != configuration.top
        ):
            raise InvalidPackage(f"Hard macro {root.ref} fixes RTL top {configuration.top!r}")
        with TemporaryDirectory(prefix="vectra-astli-") as temporary:
            directory = Path(temporary).resolve()
            candidates = self._candidates(variant, directory, exclude_macros=exclude_macros)
            return candidates.source_list(directory, selected)

    def _candidates(
        self, variant: str | None, directory: Path, *, exclude_macros: bool
    ) -> _Candidates:
        root = self.graph.record.ref
        visible = {root}
        requests = {root: _VariantRequest(variant, root)} if variant is not None else {}
        candidates = _Candidates()
        # Every consumer can request a variant before the dependency is visited.
        for ref in self.graph.consumers_first:
            if ref not in visible:
                continue
            record = self.graph.info(ref)
            requested = requests[ref].name if ref in requests else None
            configuration = RtlConfiguration.from_payload(record.payload)
            selected = _choose_variant(record, configuration, requested)
            is_macro = bool(configuration and configuration.is_macro and ref != root)
            if exclude_macros and is_macro and configuration is not None:
                candidates.add_stub(directory, ref, configuration.top)
                continue
            children = self._direct_rtl_dependencies(ref)
            visible.update(children)
            _add_requests(
                requests,
                ref,
                children,
                self._add_rtl(candidates, record, selected, is_macro=is_macro),
            )
        return candidates

    def _add_rtl(
        self,
        candidates: _Candidates,
        record: LocalRecord | Record,
        variant: str | None,
        *,
        is_macro: bool,
    ) -> dict[str, str]:
        component = self._component(record)
        sources = component.manifest.select(variant, record.ref)
        paths = component.models or source_files(
            component.root, sources.sources, component.manifest.exclude
        )
        candidates.files.update(dict.fromkeys(paths))
        candidates.incdirs.update(dict.fromkeys(include_dirs(component.root, sources.incdirs)))
        candidates.add_defines(sources.defines, record.ref)
        if is_macro:
            candidates.owners.update(dict.fromkeys(paths, record.ref))
        return sources.dependency_variants

    def _direct_rtl_dependencies(self, ref: Ref) -> tuple[Ref, ...]:
        return tuple(
            child.ref
            for child in self.graph.dependencies(ref)
            if is_packaged_rtl(child) or (child.has_source and child.ref.team in (None, "rtl"))
        )

    def _component(self, record: LocalRecord | Record) -> _Component:
        ref = record.ref
        if ref not in self.components:
            self.components[ref] = self._load_component(record)
        return self.components[ref]

    def _load_component(self, record: LocalRecord | Record) -> _Component:
        if is_packaged_rtl(record):
            installed = (
                record if isinstance(record, LocalRecord) else self.graph.get((record.ref,))[0]
            )
            return _packaged_component(installed)
        checkout = (
            record
            if isinstance(record, LocalRecord)
            else self.graph.get_with_sources((record.ref,))[0]
        )
        if checkout.source is None:
            raise InvalidPackage(f"RTL component has no source checkout: {record.ref}")
        root = checkout.source.resolve()
        return _Component(root, Sources.load(root))


def _choose_variant(
    record: LocalRecord | Record, configuration: RtlConfiguration | None, requested: str | None
) -> str | None:
    default = configuration.variant if configuration is not None else None
    if requested is None:
        return default
    if (
        isinstance(record, Record)
        and configuration
        and configuration.is_macro
        and requested != default
    ):
        raise InvalidPackage(f"Hard macro {record.ref} fixes RTL variant {default!r}")
    return requested


def _add_requests(
    requests: dict[Ref, _VariantRequest],
    parent: Ref,
    children: tuple[Ref, ...],
    variants: dict[str, str],
) -> None:
    for component, name in variants.items():
        matches = [ref for ref in children if component == f"{ref.namespace}.{ref.component}"]
        if len(matches) != 1:
            raise InvalidPackage(f"Expected one direct RTL dependency {component!r} of {parent}")
        ref = matches[0]
        previous = requests.setdefault(ref, _VariantRequest(name, parent))
        if previous.name != name:
            raise InvalidPackage(
                f"Conflicting RTL variants for {ref}: {previous.name!r} from {previous.parent} "
                f"and {name!r} from {parent}"
            )
