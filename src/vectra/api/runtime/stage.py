"""Tools and transformations use the same working recipe and dependency graph."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from frozendict import deepfreeze, frozendict
from typing_extensions import Self

from ..errors import InvalidPackage
from ..recipes import PackageRecipe
from ..records import JSON, Record
from .context import RecipeContext
from .definition import Stage

if TYPE_CHECKING:
    from ..catalog import Catalog, Graph
    from .definition import StageResult


@dataclass(frozen=True, kw_only=True)
class StageContext(RecipeContext):
    """The working package, its resolved inputs and any flow-specific tools."""

    recipe: PackageRecipe
    dev: bool = False
    _declared_stage: Stage | None = field(repr=False)
    _origin: object = field(default_factory=object, init=False, repr=False, compare=False)
    _lock: bytes | None = field(default=None, repr=False)

    @property
    def stage(self) -> Stage:
        if self._declared_stage is None:
            raise InvalidPackage(f"{self.ref} has no declared stage")
        return self._declared_stage

    @property
    def recipe_dir(self) -> Path:
        return Path(self.recipe.recipe_folder)

    @property
    def lockfile(self) -> Path:
        return self.recipe.lockfile

    @cached_property
    def options(self) -> Mapping[str, str]:
        return frozendict(self.graph.options(self.ref))

    @cached_property
    def graph(self) -> Graph:
        return self.recipe._resolve(self.catalog, dev=self.dev)

    @classmethod
    def _from_recipe(cls, catalog: Catalog, recipe: PackageRecipe, **options: Any) -> Self:
        """Capture a working invocation without running a transformation."""
        lock = recipe.lockfile.read_bytes() if recipe.lockfile.is_file() else None
        context = cls(
            catalog=catalog,
            ref=recipe._package_ref,
            recipe=recipe,
            _declared_stage=recipe.stage,
            _lock=lock,
            **options,
        )
        context.validate_inputs()
        return context

    def validate_inputs(self) -> None:
        """Check flow-specific input combinations before a tool or publication runs."""

    def run(self, directory: Path | None = None) -> StageResult:
        """Run once with these inputs and validate the prepared result."""
        from tempfile import mkdtemp

        if directory is None:
            root = self.recipe_dir / ".build"
            root.mkdir(parents=True, exist_ok=True)
            directory = Path(mkdtemp(prefix=f"{self.stage.name}-", dir=root))
        else:
            directory.mkdir(parents=True, exist_ok=True)
        result = self.stage._transform(self, directory)
        self._check_result(result)
        return replace(
            result,
            outputs=frozendict(result.outputs),
            metadata=deepfreeze(dict(result.metadata)),
            external_outputs=frozenset(result.external_outputs),
            _origin=self._origin,
        )

    def _check_result(self, result: StageResult) -> None:
        if result._origin is not None and result._origin is not self._origin:
            raise InvalidPackage("Publish this result through the context that ran the stage")
        self.stage._validate_result(result)

    def publish(self, result: StageResult | None = None) -> Record:
        """Publish prepared files against the inputs resolved for this context."""
        from .execution import _publish_stage

        return _publish_stage(self, result)

    def input_metadata(self) -> dict[str, JSON]:
        """Optional flow-specific information for inspecting inputs without running the stage."""
        return {}
