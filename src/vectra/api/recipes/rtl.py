"""Conan recipe for RTL checkouts and packaged HDL models."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from ..._internal.publication.inputs import PackageInput
from ..._internal.rtl.sources.paths import PACKAGED_SOURCES_MANIFEST
from ..config import CONFIG_FILENAME
from ..errors import InvalidPackage
from ..records import ComponentKind
from .package import PackageRecipe


class RtlRecipe(PackageRecipe):
    """Publish a Git-backed RTL project with optional typed RTL metadata."""

    track_sources = True
    component_kind = ComponentKind.SOFT_IP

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
