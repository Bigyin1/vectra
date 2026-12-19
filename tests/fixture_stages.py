"""Typed test producers for registry tests with deliberately arbitrary histories."""

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import ClassVar

from vectra._internal.publication.dependencies import upstream_history
from vectra._internal.stages import StagePins
from vectra._internal.stages.lock import merge_selections
from vectra.api.catalog import Catalog
from vectra.api.recipes import ComponentRecipe, StageRecipe
from vectra.api.records import JSON, Record, Ref
from vectra.api.runtime import RecipeContext, Stage, StageContext, StagePackage


class RegistryStage(StageRecipe):
    """Seed arbitrary registry histories independently of the tool runtime."""

    def publish(  # noqa: PLR0913
        self,
        catalog: Catalog,
        *,
        files: Mapping[str, Path] | None = None,
        payload: JSON = None,
        external_names: frozenset[str] | None = None,
        dependencies: tuple[Ref, ...] | None = None,
        selected_stages: Mapping[str, StagePins] | None = None,
    ) -> Record:
        record = self._publication_input(payload if payload is not None else {"outputs": {}})
        graph = self._resolve(catalog)
        record = upstream_history(record, graph)
        record.selected_stages = merge_selections(record.selected_stages, selected_stages or {})
        self._set_publication_files(record, files, external_names or frozenset())
        return self._publish(catalog, record, graph, dependencies)


def registry_stage(
    name: str, primary: str, packages: dict[str, str], versions: dict[str, str]
) -> type[RegistryStage]:
    def make_stage(key: str) -> Stage:
        result = type(
            key, (StagePackage,), {"schema_version": "1.0", "required_outputs": frozenset()}
        )
        return Stage(key, result, StageContext)

    class Owner(ComponentRecipe):
        primary_stage = Stage(primary, Record, RecipeContext)

        @staticmethod
        def package_name(_component: str, stage: str) -> str:
            return packages[stage]

    providers = {
        key: Owner.primary_stage if key == primary else make_stage(key) for key in packages
    }
    parents = tuple(stage.result for key, stage in providers.items() if key != name)

    class Producer(RegistryStage):
        component_recipe = Owner
        upstream: ClassVar[Mapping[Stage, str]] = {
            providers[key]: version for key, version in versions.items()
        }
        definition = replace(make_stage(name), inputs=parents)

    return Producer
