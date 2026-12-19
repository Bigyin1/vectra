"""RTL sources, metadata and release tops for a component recipe."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from vectra.api.config import CONFIG_FILENAME
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import ComponentRecipe
from vectra.api.recipes.package import PackageInput
from vectra.api.records import JSON, Ref
from vectra.api.runtime import Package, Stage
from vectra_rtl._internal.model import MACRO_KINDS, RtlTarget, rtl_kind
from vectra_rtl._internal.sources.manifest import SourcesManifest
from vectra_rtl._internal.sources.paths import PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST

from .context import RtlContext
from .packages import RtlPackage

if TYPE_CHECKING:
    from vectra.api.catalog import Graph


class RtlModelsRecipe(ComponentRecipe):
    """Expose optional RTL models from a component with its own primary package."""

    component_kind = "models"

    def source_variables_hook(self, _root: Path) -> Mapping[str, str]:
        """Provide path variable overrides for this component's source manifest.

        Called when the flow resolves RTL inputs. The root is the directory
        containing the manifest in the checkout or Conan package. The returned
        values take precedence over the process environment for this component.
        """
        return {}

    def _artifact_paths(self) -> Mapping[str, str]:
        if self.track_sources:
            return self.artifacts
        root = Path(self.recipe_folder)
        paths = dict(self.artifacts)
        for name in (PACKAGED_SOURCES_MANIFEST, CONFIG_FILENAME):
            if (root / name).is_file():
                paths.setdefault(name, name)
        return paths

    def _set_publication_files(
        self,
        record: PackageInput,
        files: Mapping[str, Path] | None,
        external_names: frozenset[str],
    ) -> None:
        declared = record.files
        super()._set_publication_files(record, files, external_names)
        if not self.track_sources:
            for name in (PACKAGED_SOURCES_MANIFEST, CONFIG_FILENAME):
                self._include_manifest(record, name, declared.get(name))

    @staticmethod
    def _include_manifest(record: PackageInput, name: str, manifest: Path | None) -> None:
        supplied = record.files.get(name)
        if (
            supplied is not None
            and supplied != manifest
            and (manifest is None or supplied.expanduser().resolve() != manifest.resolve())
        ):
            raise InvalidPackage(f"Publication must use the declared {name}")
        if manifest is not None:
            if name in record.external_names:
                raise InvalidPackage(f"{name} must be included in the Conan package")
            record.files[name] = manifest

    @classmethod
    def _model_package(cls) -> type[Package]:
        if not hasattr(cls, "primary_stage") or not issubclass(cls.primary_stage.result, Package):
            raise InvalidPackage("RTL models require a primary_stage with a typed Package")
        return cls.primary_stage.result

    def _package_payload(self, payload: JSON = None) -> dict[str, JSON]:
        self._model_package()
        data = super()._package_payload(payload)
        if data is not None and not isinstance(data, Mapping):
            raise InvalidPackage("An RTL recipe requires an object payload")
        fields = dict(data or {})
        for key in ("rtl", "rtl_kind"):
            if key in fields:
                raise InvalidPackage(
                    f"RtlRecipe reserves the '{key}' payload field for sources.yaml"
                )
        fields["rtl_kind"] = rtl_kind(self.component_kind)
        return fields


class RtlRecipe(RtlModelsRecipe):
    """Publish a Git-backed RTL project with optional typed RTL metadata."""

    track_sources = True
    component_kind = "soft-ip"

    primary_stage = Stage("rtl", RtlPackage, RtlContext)

    @staticmethod
    def _component_refs(graph: Graph) -> tuple[Ref, ...]:
        """Include macros reached through soft IP, stopping at each macro boundary."""
        from vectra_rtl._internal.resolution.targets import rtl_dependencies

        _, macros = rtl_dependencies(graph, exclude_macros=True)
        return tuple(dict.fromkeys((*macros, *ComponentRecipe._component_refs(graph))))

    def _package_payload(self, payload: JSON = None) -> dict[str, JSON]:
        fields = super()._package_payload(payload)
        if self.component_kind == "models" or not issubclass(self.primary_stage.result, RtlPackage):
            raise InvalidPackage("Use RtlModelsRecipe for models in a non-RTL package")
        if self.component_kind in MACRO_KINDS:
            fields["rtl"] = {"top": self._release_top()}
        return fields

    def _release_top(self) -> str:
        sources = self._release_sources()
        tops = {
            top
            for name in (RtlTarget.SYNTH, RtlTarget.FPGA, RtlTarget.VERIF)
            for top in sources.select(name).definition.tops or ()
        }
        if len(tops) != 1:
            raise InvalidPackage(
                f"A hard macro or compiled memory requires exactly one unique RTL top across "
                f"synth, fpga and verif in {SOURCES_MANIFEST}"
            )
        return tops.pop()

    def _release_sources(self) -> SourcesManifest:
        root = Path(self.recipe_folder).resolve()
        if self.track_sources:
            return SourcesManifest.load(root)
        manifest = self._artifact_paths().get(PACKAGED_SOURCES_MANIFEST)
        if manifest is None:
            return SourcesManifest()
        path = root / manifest
        return SourcesManifest.load(path.parent.resolve(), manifest_path=path)
