"""Load one checkout or release and prepare its selected File Sets."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property, partial
from pathlib import Path
from subprocess import SubprocessError

from vectra.api.diagnostics import error_detail, section, source_location
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.runtime import Package
from vectra_rtl.providers import RtlProvider

from ..model import (
    BuildContext,
    OmittedFileset,
    SourceLayout,
    SourceList,
    SourceOrderBlock,
    TargetOverride,
)
from ..sources.fileset import FileInputs, FileSet, resolve_fileset, unselected_inputs
from ..sources.manifest import SelectedTarget, SourcesManifest, Target
from ..sources.paths import SOURCES_MANIFEST, SourcePaths

log = logging.getLogger("vectra." + __name__)


@dataclass(frozen=True)
class ComponentSources:
    root: Path
    manifest: SourcesManifest
    target: str | None
    models: tuple[Path, ...]
    ref: Ref
    variables_hook: Callable[[Path], Mapping[str, str]] | None
    fixed_top: str | None = None
    overrides: tuple[TargetOverride, ...] = ()
    auto_incdirs: bool | None = None
    provider: RtlProvider | None = None
    package: Package | None = None
    omitted: bool = False

    @classmethod
    def empty(cls, ref: Ref) -> ComponentSources:
        return cls(Path(), SourcesManifest(), None, (), ref, None, omitted=True)

    @classmethod
    def external(cls, package: Package, provider: RtlProvider) -> ComponentSources:
        return cls(
            Path(),
            SourcesManifest(),
            None,
            (),
            package.ref,
            None,
            package=package,
            provider=provider,
        )

    @cached_property
    def configuration(self) -> SelectedTarget:
        try:
            if self.provider is not None or self.omitted:
                # A transparent node forwards the requested mode, even for custom targets.
                name = self.target or "default"
                return SelectedTarget(name, Target(), name)
            return self.manifest.select(self.target)
        except InvalidPackage as error:
            raise InvalidPackage(
                f"{source_location(self.root / SOURCES_MANIFEST)}: {error}"
            ) from error

    def _source_variables(self) -> Mapping[str, str]:
        if self.variables_hook is None:
            return {}
        try:
            values = self.variables_hook(self.root)
        except (OSError, ValueError, SubprocessError) as error:
            raise InvalidPackage(
                f"Could not prepare source variables for {self.ref} "
                f"in {self.root}: {error_detail(error)}"
            ) from error
        if not isinstance(values, Mapping) or any(
            not isinstance(key, str) or not isinstance(value, str) for key, value in values.items()
        ):
            raise InvalidPackage(f"Source variables for {self.root} must be a mapping of strings")
        return values

    @cached_property
    def paths(self) -> SourcePaths:
        return self.manifest.source_paths(self.root, self._source_variables())

    def resolve(
        self,
        ref: Ref,
        options: Mapping[str, str],
        context: BuildContext,
    ) -> SourceList:
        if self.omitted:
            return SourceList(files=(), target=self.configuration.name, context=context)
        if self.provider is not None and self.package is not None:
            return self.provider.sources(
                self.package, target=self.target or "default", context=context
            )
        if log.isEnabledFor(logging.DEBUG) and self.manifest.filesets:
            log.debug("Source manifest: %s", source_location(self.root / SOURCES_MANIFEST))
        log.debug("Preparing source variables for %s", ref)
        paths = self.paths
        inputs = self._inputs(paths, ref, options, context)
        leaf = [item for item in inputs.values() if item.blackbox]
        files = tuple(dict.fromkeys(file for item in inputs.values() for file in item.files))
        return SourceList(
            files=files,
            target=self.configuration.name,
            context=context,
            incdirs=tuple(dict.fromkeys(path for item in inputs.values() for path in item.incdirs)),
            defines=tuple(self.configuration.definition.defines),
            tops=(self.fixed_top,)
            if self.fixed_top is not None
            else self.manifest.resolve_tops(self.configuration, lambda name: inputs[name].files),
            vlibs=tuple(dict.fromkeys(path for item in inputs.values() for path in item.vlibs)),
            blackbox_files=tuple(dict.fromkeys(p for item in leaf for p in item.files)),
            blackbox_vlibs=tuple(dict.fromkeys(p for item in leaf for p in item.vlibs)),
            blackboxes=tuple(dict.fromkeys(n for item in inputs.values() for n in item.modules)),
            excluded_files=tuple(path for item in inputs.values() for path in item.excluded_files),
            _layout=SourceLayout(
                groups=tuple(
                    SourceOrderBlock(item.files, ref, self.configuration.name, name, item.add)
                    for name, item in inputs.items()
                    if item.files
                ),
                omitted_filesets=tuple(self._unselected_filesets(paths, ref, options, context)),
            ),
        )

    def _inputs(
        self,
        paths: SourcePaths,
        ref: Ref,
        options: Mapping[str, str],
        context: BuildContext,
    ) -> dict[str, FileInputs]:
        if self.models:
            models = FileSet(add=list(map(str, self.models)))
            return {"rtl": resolve_fileset(paths, models, ())}
        result = {}
        for name in self.configuration.filesets:
            with section(log, "Resolving File Set %r in %s", name, ref):
                definition = self.manifest.filesets[name]
                selectors = definition.selected(options, context, f"{ref}, File Set {name!r}")
                item = resolve_fileset(paths, definition, selectors, name=name)
                result[name] = item
                log.debug(
                    "Files=%d exclusions=%d incdirs=%d vlibs=%d",
                    len(item.files),
                    len(item.excluded_files),
                    len(item.incdirs),
                    len(item.vlibs),
                )
        return result

    def _unselected_filesets(
        self, paths: SourcePaths, ref: Ref, options: Mapping[str, str], context: BuildContext
    ) -> Iterable[OmittedFileset]:
        selected = frozenset(self.configuration.filesets)
        for name, definition in self.manifest.filesets.items():
            if name not in selected and not definition.blackbox:
                cases = definition.selected(options, context, name, required=False)
                yield OmittedFileset(
                    ref, name, partial(unselected_inputs, paths, definition, cases)
                )
