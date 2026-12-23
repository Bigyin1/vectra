"""Load one checkout or release and prepare its selected File Sets."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from functools import cached_property, partial
from pathlib import Path
from subprocess import SubprocessError

from vectra.api.diagnostics import error_detail, section, source_location
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.runtime import Context, Interface, Package
from vectra_rtl.packages import RtlSources
from vectra_rtl.providers import RtlProvider, RtlSelection

from ..metadata import read_rtl_metadata
from ..model import (
    BuildContext,
    OmittedFileset,
    RtlInputs,
    SourceOrderBlock,
)
from ..sources.fileset import FileInputs, FileSet, resolve_fileset, unselected_inputs
from ..sources.manifest import SourcesManifest
from ..sources.paths import HDL_SUFFIXES, PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST, SourcePaths

log = logging.getLogger("vectra." + __name__)


class ManifestProvider(RtlProvider[Interface]):
    """Read one selected native interface from a checkout or packaged models."""

    def __init__(self, ctx: Context, package: Package) -> None:
        self.interface = ctx.interface_type(package, RtlSources.id) or RtlSources
        self.ctx = ctx
        self.package = package
        self.ref = package.ref

    def needs_checkout(self, model: Interface) -> bool:
        return model.has_source

    def select_target(
        self,
        model: Interface,
        *,
        target: str,
        context: BuildContext,  # noqa: ARG002
    ) -> RtlSelection:
        directory = self.ctx.source_directory(model)
        if directory is None:
            self.root, self.manifest, self.models = _packaged_sources(self.ref, model.files)
        else:
            self.root = directory
            self.manifest = SourcesManifest.load(directory)
            self.models = ()
        try:
            self.configuration = self.manifest.select(target)
        except InvalidPackage as error:
            raise InvalidPackage(
                f"{source_location(self.root / SOURCES_MANIFEST)}: {error}"
            ) from error
        metadata = read_rtl_metadata(model.payload)
        local = self.ctx.working and self.ctx.ref == self.ref
        return RtlSelection(
            self.configuration.name,
            self.configuration.dependency_default,
            self.configuration.definition.dependency_targets,
            fixed_top=metadata.top if metadata and not local else None,
            auto_incdirs=self.manifest.auto_incdirs
            if "auto_incdirs" in self.manifest.model_fields_set
            else None,
            single_unit=self.manifest.single_unit,
            sort_packages=self.manifest.sort_packages,
        )

    def _source_variables(self) -> Mapping[str, str]:
        try:
            values = self.ctx.source_variables(self.package, self.interface, self.root)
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

    def sources(self, model: Interface, *, target: str, context: BuildContext) -> RtlInputs:
        ref, options = self.ref, model.options or {}
        if log.isEnabledFor(logging.DEBUG) and self.manifest.filesets:
            log.debug("Source manifest: %s", source_location(self.root / SOURCES_MANIFEST))
        log.debug("Preparing source variables for %s, target %s", ref, target)
        paths = self.paths
        log.debug("Selected File Sets for %s: %s", ref, ", ".join(self.configuration.filesets))
        inputs = self._inputs(paths, ref, options, context)
        leaf = [item for item in inputs.values() if item.blackbox]
        files = tuple(dict.fromkeys(file for item in inputs.values() for file in item.files))
        return RtlInputs(
            files=files,
            incdirs=tuple(dict.fromkeys(path for item in inputs.values() for path in item.incdirs)),
            defines=tuple(self.configuration.definition.defines),
            tops=self.manifest.resolve_tops(self.configuration, lambda name: inputs[name].files),
            vlibs=tuple(dict.fromkeys(path for item in inputs.values() for path in item.vlibs)),
            blackbox_files=tuple(dict.fromkeys(p for item in leaf for p in item.files)),
            blackbox_vlibs=tuple(dict.fromkeys(p for item in leaf for p in item.vlibs)),
            blackboxes=tuple(dict.fromkeys(n for item in inputs.values() for n in item.modules)),
            excluded_files=tuple(path for item in inputs.values() for path in item.excluded_files),
            groups=tuple(
                SourceOrderBlock(item.files, ref, self.configuration.name, name, item.add)
                for name, item in inputs.items()
                if item.files
            ),
            omitted_filesets=tuple(self._unselected_filesets(paths, ref, options, context)),
            discover_incdirs=paths.header_directories,
            omission_guard=partial(
                self.manifest.skipped_omission_roots, paths, self.configuration.filesets
            )
            if any(f.blackbox for f in self.manifest.filesets.values())
            else None,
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


def _packaged_sources(
    ref: Ref,
    files: Mapping[str, Path],
) -> tuple[Path, SourcesManifest, tuple[Path, ...]]:
    if manifest := files.get(PACKAGED_SOURCES_MANIFEST):
        root = manifest.parent.resolve()
        return root, SourcesManifest.load(root, manifest_path=manifest), ()
    models = tuple(
        path.resolve()
        for name, path in files.items()
        if name.startswith("rtl/") and path.suffix.lower() in HDL_SUFFIXES
    )
    if not models:
        raise InvalidPackage(f"RTL component {ref} has no models under rtl/")
    if missing := next((path for path in models if not path.is_file()), None):
        raise InvalidPackage(f"Missing RTL model {missing} for {ref}")
    return models[0].parent, SourcesManifest(), models
