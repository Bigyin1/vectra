"""Catalog fixture that records successful publications for failure reports."""

from pathlib import Path

from ..api.catalog import Catalog
from ..api.records import LocalRecord, Record, Ref

FIXTURE_RECIPE = Path(__file__).with_name("_record_recipe.py")


class _RecordingCatalog(Catalog):
    def __init__(self, home: Path, published: list[Ref], *, timeout: float) -> None:
        super().__init__(home, timeout=timeout)
        self._published = published

    def publish(
        self,
        recipe_file: Path,
        record: LocalRecord,
        *,
        dependencies: tuple[Ref, ...] = (),
        lockfile: Path | None = None,
    ) -> Record:
        installed = super().publish(
            recipe_file, record, dependencies=dependencies, lockfile=lockfile
        )
        self._published.append(installed.ref)
        return installed
