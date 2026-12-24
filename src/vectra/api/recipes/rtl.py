"""Conan recipe for RTL checkouts and packaged HDL models."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from ..._internal import PACKAGED_SOURCES_MANIFEST
from ..._internal.errors import InvalidPackage
from ..._internal.packages.records import package_types
from ..._internal.publication.inputs import PackageInput
from .package import PackageRecipe


class RtlRecipe(PackageRecipe):
    """Add the rtl type to declared groups and track Git sources by default."""

    track_sources = True

    @property
    def _package_types(self) -> tuple[str, ...]:
        return package_types(self.types, rtl=True)

    def source_variables_hook(self, _root: Path) -> Mapping[str, str]:
        """Provide path variable overrides for this component's source manifest.

        Called when the flow resolves RTL inputs. The root is the directory
        containing the manifest in the checkout or Conan package. The returned
        values take precedence over the process environment for this component.
        """
        return {}

    def _publication_input(self, *, editable: bool = False) -> PackageInput:
        record = super()._publication_input(editable=editable)
        if self.track_sources:
            return record
        name = PACKAGED_SOURCES_MANIFEST
        path = Path(self.recipe_folder) / name
        if name in record.external_names:
            raise InvalidPackage(f"{name} must be included in the Conan package")
        if name in record.files and record.files[name].resolve() != path.resolve():
            raise InvalidPackage(f"Publication must use the declared {name}")
        if path.is_file():
            record.files[name] = path
        return record
