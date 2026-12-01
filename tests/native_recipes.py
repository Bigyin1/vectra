"""Stored recipe fixtures for tests of Conan's native file format."""

import os
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from conan.tools.files import copy  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from vectra.api.records import LocalRecord
from vectra.testing._record_recipe import FixtureRecipe


class SeedRecipe(FixtureRecipe):
    """Export a synthetic cache fixture assembled on disk by a test."""

    exports = "record.json"

    def export(self) -> None:
        directory = Path(self.recipe_folder)
        marker = directory / "source-path.txt"
        if marker.is_file():
            Git(self, marker.read_text()).coordinates_to_conandata(repository=True)

    def package(self) -> None:
        copy(
            self,
            "*",
            src=os.path.join(self.source_folder, "artifacts"),
            dst=os.path.join(self.package_folder, "artifacts"),
        )


class LocalRecipe:
    """A local package description ready to be written into a staging directory."""

    def __init__(self, record: LocalRecord, requirements: tuple[str, ...] = ()) -> None:
        self.record = record
        self.requirements = tuple(sorted(set(requirements)))

    def write(self, directory: Path) -> None:
        """Build a stored recipe fixture on disk for native Conan boundary tests."""
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "conanfile.py").write_text(
            "from tests.native_recipes import SeedRecipe\n\nclass Recipe(SeedRecipe):\n    pass\n"
        )
        data = {"ref": str(self.record.ref.without_revision()), "requires": list(self.requirements)}
        (directory / "conandata.yml").write_text(yaml.safe_dump(data), encoding="utf-8")

        (directory / "record.json").write_text(self.record.to_json())
        if self.record.source is not None:
            (directory / "source-path.txt").write_text(str(self.record.source))
