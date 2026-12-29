"""Resolve an RTL project or dependency and expand each selected package."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from subprocess import SubprocessError

from ....api import PackageRecipe
from ... import PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST
from ...errors import InvalidPackage
from ...log_sections import error_detail, section, source_location
from ...packages.catalog import Catalog
from ...packages.graph import Dependency, Graph
from ...packages.records import Ref
from ..model import BuildContext
from ..sources.fileset import FileInputs, resolve_fileset, selected_cases
from ..sources.manifest import SelectedTarget, SourcesManifest
from ..sources.paths import SourcePaths

log = logging.getLogger(__name__)


def working_sources(recipe: PackageRecipe, target: str | None) -> PackageSources:
    package_root = Path(recipe.recipe_folder).resolve()
    if recipe.track_sources:
        root = package_root
        manifest = SourcesManifest.load(root)
    else:
        local = recipe._publication_input()
        path = local.files.get(PACKAGED_SOURCES_MANIFEST)
        if path is None:
            raise InvalidPackage(f"RTL component {local.ref} requires {PACKAGED_SOURCES_MANIFEST}")
        root = path.parent.resolve()
        manifest = SourcesManifest.load(root, manifest_path=path)
    return PackageSources(root, manifest, target, recipe, package_root=package_root)


def declared_sources(
    dependency: Dependency, target: str | None, *, is_root: bool = False
) -> PackageSources:
    record = dependency.record
    native_recipe = dependency.package
    recipe = native_recipe if isinstance(native_recipe, PackageRecipe) else None
    root = dependency.source_directory()
    if root is None:
        raise InvalidPackage(f"RTL component {record.ref} requires {PACKAGED_SOURCES_MANIFEST}")
    manifest = SourcesManifest.load(
        root, manifest_path=record.files.get(PACKAGED_SOURCES_MANIFEST), dependency=not is_root
    )
    return PackageSources(
        root,
        manifest,
        target,
        recipe,
        package_root=dependency.artifact_root,
    )


@dataclass(frozen=True)
class PackageSources:
    root: Path
    manifest: SourcesManifest
    target: str | None
    recipe: PackageRecipe | None
    package_root: Path
    fixed_top: str | None = None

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
        return SourcePaths(self.root, self._source_variables(), self.package_root)

    def expand(
        self,
        ref: Ref,
        options: Mapping[str, str],
        context: BuildContext,
    ) -> tuple[list[FileInputs], list[str]]:
        log.debug("Source manifest: %s", source_location(self.root / SOURCES_MANIFEST))
        try:
            target = self.configuration.definition
        except InvalidPackage as error:
            raise InvalidPackage(f"{ref}: {error}") from error
        paths = self.paths
        result = []
        cases = selected_cases(
            target.select, options, context, f"{ref}, target {self.configuration.name!r}"
        )
        inputs = (target, *cases)
        defines = [value for part in inputs for value in part.defines]
        for name in dict.fromkeys(name for part in inputs for name in part.filesets):
            with section(log, "Resolving File Set %r in %s", name, ref):
                definition = self.manifest.filesets[name]
                selectors = selected_cases(
                    definition.select, options, context, f"{ref}, File Set {name!r}"
                )
                item = resolve_fileset(paths, definition, selectors, name=name)
                result.append(item)
                log.debug(
                    "Files=%d exclusions=%d incdirs=%d vlibs=%d",
                    len(item.files),
                    len(item.excluded_files),
                    len(item.incdirs),
                    len(item.vlibs),
                )
        return result, defines


def resolve_source_root(  # noqa: PLR0913 - Graph and target selection options.
    catalog: Catalog,
    project: PackageRecipe | Ref,
    *,
    input_name: str | None,
    dev: bool,
    target: str | None = None,
    lockfile: Path | None = None,
) -> tuple[Graph, Ref, PackageSources]:
    """Load the selected RTL manifest before choosing a target or expanding file sets."""
    graph = catalog.installed_graph(project, dev=dev, lockfile=lockfile)
    if input_name is not None:
        matches = [
            dep
            for dep in graph.inputs
            if dep.record.ref.package_name == input_name and "rtl" in dep.record.pkg_types
        ]
        if len(matches) != 1:
            raise InvalidPackage(f"Expected one RTL input named {input_name}, found {len(matches)}")
        dependency = matches[0]
    elif isinstance(project, Ref):
        dependency = graph.dependency(graph.root_ref)
    else:
        return graph, graph.root_ref, working_sources(project, target)
    return graph, dependency.record.ref, declared_sources(dependency, target, is_root=True)
