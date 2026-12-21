"""RTL sources, metadata and release tops for a component recipe."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar

from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import JSON
from vectra.api.runtime import Package
from vectra_rtl._internal.model import RtlTarget, rtl_policy
from vectra_rtl._internal.sources.manifest import SourcesManifest
from vectra_rtl._internal.sources.paths import PACKAGED_SOURCES_MANIFEST, SOURCES_MANIFEST

from .context import RtlContext
from .packages import RtlSources


class RtlModelsRecipe(PackageRecipe):
    """Expose optional RTL models from a package."""

    rtl_kind = "models"
    macro_boundary: bool | None = None
    result: ClassVar[type[Package]] = RtlSources

    @classmethod
    def validate_result_type(cls) -> None:
        super().validate_result_type()
        if cls.result.interface_type(RtlSources.id) is None:
            raise InvalidPackage("RTL models require the RtlSources interface")

    def source_variables_hook(self, _root: Path) -> Mapping[str, str]:
        """Provide path variable overrides for this component's source manifest.

        Called when the flow resolves RTL inputs. The root is the directory
        containing the manifest in the checkout or Conan package. The returned
        values take precedence over the process environment for this component.
        """
        return {}

    def artifact_paths(self) -> Mapping[str, str]:
        if self.track_sources:
            return self.artifacts
        root = Path(self.recipe_folder)
        paths = dict(self.artifacts)
        if (root / PACKAGED_SOURCES_MANIFEST).is_file():
            paths.setdefault(PACKAGED_SOURCES_MANIFEST, PACKAGED_SOURCES_MANIFEST)
        return paths

    def prepare_publication_files(
        self, files: dict[str, Path], external_names: frozenset[str]
    ) -> None:
        if self.track_sources:
            return
        name = PACKAGED_SOURCES_MANIFEST
        manifest = self.declared_files().get(name)
        supplied = files.get(name)
        if (
            supplied is not None
            and supplied != manifest
            and (manifest is None or supplied.expanduser().resolve() != manifest.resolve())
        ):
            raise InvalidPackage(f"Publication must use the declared {name}")
        if manifest is not None:
            if name in external_names:
                raise InvalidPackage(f"{name} must be included in the Conan package")
            files[name] = manifest

    def interface_metadata(
        self, interface_id: str, metadata: Mapping[str, JSON]
    ) -> dict[str, JSON]:
        fields = dict(super().interface_metadata(interface_id, metadata))
        if interface_id != RtlSources.id:
            return fields
        for key in ("rtl", "rtl_kind", "macro_boundary"):
            if key in fields:
                raise InvalidPackage(
                    f"RtlRecipe reserves the '{key}' payload field for sources.yaml"
                )
        kind, boundary = rtl_policy(self.rtl_kind, self.macro_boundary)
        fields["rtl_kind"] = kind
        if self.macro_boundary is not None:
            fields["macro_boundary"] = boundary
        if boundary:
            fields["rtl"] = {"top": self._release_top()}
        return fields

    def _release_top(self) -> str:
        sources = self._release_sources()
        tops = {
            top
            for name in (RtlTarget.SYNTH, RtlTarget.FPGA, RtlTarget.VERIF)
            for top in sources.select(name).definition.declared_tops
        }
        if len(tops) != 1:
            raise InvalidPackage(
                f"An RTL macro boundary requires exactly one unique RTL top across "
                f"synth, fpga and verif in {SOURCES_MANIFEST}"
            )
        return tops.pop()

    def _release_sources(self) -> SourcesManifest:
        root = Path(self.recipe_folder).resolve()
        if self.track_sources:
            return SourcesManifest.load(root)
        manifest = self.artifact_paths().get(PACKAGED_SOURCES_MANIFEST)
        if manifest is None:
            return SourcesManifest()
        path = root / manifest
        return SourcesManifest.load(path.parent.resolve(), manifest_path=path)


class RtlRecipe(RtlModelsRecipe):
    """Publish a Git-backed RTL project with optional typed RTL metadata."""

    track_sources = True
    rtl_kind = "soft-ip"

    result: ClassVar[type[Package]] = RtlSources
    context_type: ClassVar[type[RtlContext]] = RtlContext

    def interface_metadata(
        self, interface_id: str, metadata: Mapping[str, JSON]
    ) -> dict[str, JSON]:
        fields = super().interface_metadata(interface_id, metadata)
        if interface_id != RtlSources.id:
            return fields
        if self.rtl_kind == "models":
            raise InvalidPackage("Use RtlModelsRecipe for models in a non-RTL package")
        return fields
