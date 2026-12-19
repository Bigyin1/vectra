"""Load one checkout or release and prepare its selected File Sets."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property, partial
from pathlib import Path
from subprocess import SubprocessError
from typing import TYPE_CHECKING

from vectra.api.catalog import Graph
from vectra.api.config import CONFIG_FILENAME
from vectra.api.diagnostics import error_detail, section, source_location
from vectra.api.errors import InvalidPackage
from vectra.api.records import Record, Ref
from vectra_rtl.config import _dependency_auto_incdirs
from vectra_rtl.recipes import RtlModelsRecipe

from ..metadata import is_macro_primary, is_rtl_model_package, read_rtl_metadata, rtl_kind_of
from ..model import (
    BuildContext,
    OmittedFileset,
    SourceLayout,
    SourceList,
    SourceOrderBlock,
    TargetOverride,
)
from ..sources.fileset import FileInputs, FileSet, resolve_fileset, unselected_inputs
from ..sources.manifest import SelectedTarget, SourcesManifest
from ..sources.paths import HDL_SUFFIXES, PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST, SourcePaths

if TYPE_CHECKING:
    from vectra.api.recipes import PackageRecipe

log = logging.getLogger("vectra." + __name__)


def working_sources(recipe: PackageRecipe, target: str | None) -> ComponentSources:
    models: tuple[Path, ...]
    if recipe.track_sources:
        root = Path(recipe.recipe_folder).resolve()
        manifest, models = SourcesManifest.load(root), ()
    else:
        root, manifest, models = _packaged_sources(recipe._package_ref, recipe._declared_files())
    return ComponentSources(
        root,
        manifest,
        target,
        models,
        recipe if isinstance(recipe, RtlModelsRecipe) else None,
    )


def declared_sources(graph: Graph, record: Record, target: str | None) -> ComponentSources:
    native_recipe = graph.loaded_recipe(record.ref)
    recipe = native_recipe if isinstance(native_recipe, RtlModelsRecipe) else None
    from_checkout = record.has_source
    if record.is_editable:
        from_checkout = (
            recipe.track_sources if recipe is not None else not is_rtl_model_package(record)
        )
    fixed_top = _published_top(record)
    if not from_checkout:
        root, manifest, models = _packaged_sources(record.ref, record.files)
        config_path = record.files.get(CONFIG_FILENAME)
    else:
        root = graph.recipe_source_directory(record)
        manifest, models = SourcesManifest.load(root), ()
        config_path = root / CONFIG_FILENAME
    return ComponentSources(
        root,
        manifest,
        target,
        models,
        recipe,
        fixed_top,
        soft_ip=rtl_kind_of(record) == "soft-ip",
        auto_incdirs=None
        if record.ref == graph.root_ref
        else _dependency_auto_incdirs(config_path),
    )


def _published_top(record: Record) -> str | None:
    configuration = read_rtl_metadata(record.payload)
    if not is_macro_primary(record):
        return None
    if configuration is None or configuration.top is None:
        raise InvalidPackage(
            f"Hard macro or compiled memory {record.ref} requires a published RTL top"
        )
    return configuration.top


@dataclass(frozen=True)
class ComponentSources:
    root: Path
    manifest: SourcesManifest
    target: str | None
    models: tuple[Path, ...]
    recipe: RtlModelsRecipe | None
    fixed_top: str | None = None
    overrides: tuple[TargetOverride, ...] = ()
    auto_incdirs: bool | None = None
    soft_ip: bool = False

    @cached_property
    def configuration(self) -> SelectedTarget:
        try:
            return self.manifest.select(self.target)
        except InvalidPackage as error:
            raise InvalidPackage(
                f"{source_location(self.root / SOURCES_MANIFEST)}: {error}"
            ) from error

    def _source_variables(self) -> Mapping[str, str]:
        if self.recipe is None:
            return {}
        try:
            values = self.recipe.source_variables_hook(self.root)
        except (OSError, ValueError, SubprocessError) as error:
            raise InvalidPackage(
                f"Could not prepare source variables for {self.recipe._package_ref} "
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
        if log.isEnabledFor(logging.DEBUG) and self.manifest.filesets:
            log.debug("Source manifest: %s", source_location(self.root / SOURCES_MANIFEST))
        log.debug("Preparing source variables for %s", ref)
        paths = self.paths
        inputs = self._inputs(paths, ref, options, context)
        encrypted = [item for item in inputs.values() if item.encrypted]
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
            encrypted_files=tuple(dict.fromkeys(p for item in encrypted for p in item.files)),
            encrypted_vlibs=tuple(dict.fromkeys(p for item in encrypted for p in item.vlibs)),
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
            if name not in selected and not definition.skip_pyslang:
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
