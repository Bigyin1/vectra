"""Stored recipe fixtures for tests of Conan's native file format."""

import os
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from conan.tools.files import copy  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from tests._record_recipe import FixtureRecipe
from vectra._internal.packages.metadata import PackageMetadata, RecipeSpec
from vectra._internal.publication import PackageInput


class SeedRecipe(FixtureRecipe):
    """Export a synthetic cache fixture assembled on disk by a test."""

    def export(self) -> None:
        directory = Path(self.recipe_folder)
        marker = directory / "source-path.txt"
        if marker.is_file():
            Git(self, marker.read_text()).coordinates_to_conandata(repository=True)

    def package(self) -> None:
        directory = Path(self.package_metadata_folder) / "vectra"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "history.json").write_text("{}")
        (directory / "result.json").write_bytes(
            (Path(self.recipe_folder) / "result.json").read_bytes()
        )
        copy(
            self,
            "*",
            src=os.path.join(self.source_folder, "artifacts"),
            dst=os.path.join(self.package_folder, "artifacts"),
        )


class LocalRecipe:
    """A local package description ready to be written into a staging directory."""

    def __init__(self, record: PackageInput, requirements: tuple[str, ...] = ()) -> None:
        self.record = record
        self.requirements = tuple(sorted(set(requirements)))

    def write(self, directory: Path) -> None:
        """Build a stored recipe fixture on disk for native Conan boundary tests."""
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "conanfile.py").write_text(
            "from tests.native_recipes import SeedRecipe\n\nclass Recipe(SeedRecipe):\n    pass\n"
        )
        metadata = PackageMetadata.model_validate(self.record._metadata())
        spec, result = RecipeSpec.split(metadata, {})
        data = {
            "ref": str(self.record.ref.without_revision()),
            "requires": list(self.requirements),
            "vectra": spec.model_dump(mode="json"),
        }
        (directory / "result.json").write_text(result.model_dump_json())
        (directory / "conandata.yml").write_text(yaml.safe_dump(data), encoding="utf-8")

        if self.record.source is not None:
            (directory / "source-path.txt").write_text(str(self.record.source))
