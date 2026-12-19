"""A flow declares transformations separately from project recipes."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Generic, TypeAlias

from typing_extensions import TypeVar

from ... import timed
from ..errors import InvalidPackage
from ..package import Package
from ..records import JSON, Record
from .outputs import StagePackage

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..records import Ref
    from .context import RecipeContext


InputPackage: TypeAlias = Record | Package
ResultT_co = TypeVar("ResultT_co", bound=InputPackage, default=InputPackage, covariant=True)


@dataclass(frozen=True)
class StageResult:
    """Files produced by a tool and result-specific JSON metadata."""

    outputs: Mapping[str, Path]
    metadata: Mapping[str, JSON] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if any(not isinstance(key, str) or not key for key in self.outputs):
            raise InvalidPackage("Stage outputs require non-empty string roles")


@dataclass(frozen=True, eq=False)
class Stage(Generic[ResultT_co]):
    """A named producer. Input types describe contracts, independent of versions."""

    name: str
    result: type[ResultT_co]
    context: type[RecipeContext]
    inputs: tuple[type, ...] = ()
    run: Callable[..., StageResult] | None = None
    check_input: Callable[[StagePackage], None] | None = None

    def __post_init__(self) -> None:
        if not self.name or len(set(self.inputs)) != len(self.inputs):
            raise InvalidPackage(f"Duplicate input or empty stage name for {self.name!r}")

    def _check_inputs(self, parents: Mapping[str, Stage]) -> None:
        """Each contract must match exactly one distinct upstream producer."""
        matched = set()
        for contract in self.inputs:
            matches = [s.name for s in parents.values() if issubclass(s.result, contract)]
            if len(matches) == 1:
                matched.add(matches[0])
        if matched != parents.keys() or len(matched) != len(self.inputs):
            expected = tuple(kind.__name__ for kind in self.inputs)
            raise InvalidPackage(
                f"Stage {self.name!r} requires upstream stages providing {expected}, "
                f"got {sorted(parents)}"
            )

    def _check_result_type(self, actual: type[InputPackage]) -> None:
        """A stage with the same name in another flow can have a different result."""
        if not issubclass(actual, self.result):
            raise InvalidPackage(
                f"Stage {self.name!r} returns {actual.__name__}, expected {self.result.__name__}"
            )

    def _check_reader(self, package: InputPackage) -> None:
        self._check_result_type(type(package))
        if (
            isinstance(package, Package)
            and issubclass(self.result, Package)
            and type(package) is not self.result
        ):
            self.result.check_schema(package._record)

    @property
    def _requires_sources(self) -> bool:
        return issubclass(self.result, Package) and self.result._source_policy == "required"

    @property
    def _with_sources(self) -> bool:
        return issubclass(self.result, Package) and self.result._source_policy != "none"

    def _load(self, graph: Graph, ref: Ref) -> InputPackage:
        """Read a direct input or component primary under the result's source policy."""
        if self._with_sources and graph.info(ref).has_source:
            record = graph.get((ref,), with_sources=True)[0]
        else:
            record = graph.artifact(ref)
        if issubclass(self.result, StagePackage):
            return self._wrap(record)
        if not record.is_primary:
            raise InvalidPackage(f"Expected primary input for {self.name}, got {ref}")
        return self.result(record) if issubclass(self.result, Package) else record

    def _wrap(self, record: Record) -> StagePackage:
        """Check the concrete producer identity before checking its schema."""
        if record.stage != self.name or not issubclass(self.result, StagePackage):
            raise InvalidPackage(f"{record.ref} is not a result of stage {self.name!r}")
        return self.result(record)

    def _transform(self, context: RecipeContext, directory: Path) -> StageResult:
        """Run the transformation in its declared context."""
        from .stage import StageContext

        if isinstance(context, StageContext) and context.definition is not self:
            raise InvalidPackage(f"Expected context for {self.name}, got {context.definition.name}")
        if self.run is None or not isinstance(context, self.context):
            raise InvalidPackage(f"Cannot execute {self.name} with {type(context).__name__}")
        with timed(f"Running {self.name} in {directory}", logger=logging.getLogger(__name__)):
            return self.run(context, directory)

    def _validate_result(self, result: StageResult) -> None:
        if "outputs" in result.metadata:
            raise InvalidPackage("Stage metadata reserves the outputs key")
        reader = self.result if issubclass(self.result, Package) else Package
        reader._validate_outputs(self.name, result.outputs)
