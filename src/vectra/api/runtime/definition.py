"""A flow declares transformations separately from project recipes."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic

from typing_extensions import TypeVar

from ... import timed
from ..errors import InvalidPackage
from ..package import Package
from ..records import JSON

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..._internal.publication.inputs import PackageInput
    from ..._internal.stages import StagePins
    from ..records import Record, Ref
    from .stage import StageContext


ResultT_co = TypeVar("ResultT_co", bound=Package, default=Package, covariant=True)


ContextT = TypeVar("ContextT", bound="StageContext", default=Any)


@dataclass(frozen=True)
class StageResult:
    """Files produced by a tool and result-specific JSON metadata."""

    outputs: Mapping[str, Path]
    metadata: Mapping[str, JSON] = field(default_factory=dict)

    external_outputs: frozenset[str] = field(default=frozenset(), kw_only=True)
    _origin: object | None = field(default=None, repr=False, compare=False, kw_only=True)
    _package: type[Package] | None = field(default=None, repr=False, kw_only=True)
    _selected_stages: Mapping[str, StagePins] | None = field(
        default=None, repr=False, compare=False, kw_only=True
    )

    def __post_init__(self) -> None:
        if self.external_outputs - self.outputs.keys():
            raise InvalidPackage("External outputs must be declared in the result")
        if any(not isinstance(key, str) or not key for key in self.outputs):
            raise InvalidPackage("Stage outputs require non-empty string roles")


@dataclass(frozen=True, eq=False)
class Stage(Generic[ResultT_co, ContextT]):
    """A named transformation with a concrete result and a flow-owned context."""

    name: str
    result: type[ResultT_co]
    context: type[ContextT]
    run: Callable[[ContextT, Path], StageResult] | None = None

    def __post_init__(self) -> None:
        from .stage import StageContext

        self._schema_version()
        if not issubclass(self.context, StageContext):
            raise InvalidPackage(f"Stage {self.name!r} requires a StageContext subclass")
        if not self.name:
            raise InvalidPackage("Empty stage name")

    def _check_result_type(self, actual: type[Package]) -> None:
        """A stage with the same name in another flow can have a different result."""
        if actual is not self.result:
            raise InvalidPackage(
                f"Stage {self.name!r} returns {actual.__name__}, expected {self.result.__name__}"
            )

    def _schema_version(self) -> str:
        from ..._internal.packages.metadata import result_schema

        if not isinstance(self.result, type) or not issubclass(self.result, Package):
            raise InvalidPackage(f"Stage {self.name!r} requires a Package subclass")
        return result_schema(getattr(self.result, "schema_version", None), self.result.__name__)

    @property
    def _requires_sources(self) -> bool:
        return self.result._source_policy == "required"

    @property
    def _with_sources(self) -> bool:
        return self.result._source_policy != "none"

    def _load(self, graph: Graph, ref: Ref) -> Package:
        """Read a direct input or component primary under the result's source policy."""
        info = graph.info(ref)
        self.result.check_schema(info)
        if self._with_sources and info.has_source:
            record = graph.get((ref,), with_sources=True)[0]
        else:
            record = graph.artifact(ref)
        if record.stage is None and not record.is_primary:
            raise InvalidPackage(f"Expected primary input for {self.name}, got {ref}")
        result = self._wrap(record) if record.stage is not None else self.result(record)
        if record.is_editable and self.run is not None:
            self._check_local_inputs(result, record)
        return result

    def _check_local_inputs(self, result: Package, record: Record) -> None:
        missing = [role for role in self.result.required_outputs if not result.has_output(role)]
        if missing or (self.result._metadata_fields and not record.payload and not record.files):
            raise InvalidPackage(
                f"No complete local result for {record.ref}. "
                f"Run stage '{self.name}' in {record.source} first"
            )

    def _wrap(self, record: Record) -> Package:
        """Check the concrete producer identity before checking its schema."""
        if record.stage != self.name:
            raise InvalidPackage(f"{record.ref} is not a result of stage {self.name!r}")
        return self.result(record)

    def _transform(self, context: ContextT, directory: Path) -> StageResult:
        """Run the transformation in its declared context."""
        if context.stage is not self:
            raise InvalidPackage(f"Expected context for {self.name}, got {context.stage.name}")
        if self.run is None or not isinstance(context, self.context):
            raise InvalidPackage(f"Cannot execute {self.name} with {type(context).__name__}")
        with timed(f"Running {self.name} in {directory}", logger=logging.getLogger(__name__)):
            return self.run(context, directory)

    def _validate_declared(self, record: PackageInput) -> None:
        """Publish the files declared in the recipe with their original names."""
        reader = self.result
        record.external_names |= reader.external_outputs.intersection(record.files)
        reader._validate_outputs(self.name, record.files, external=record.external_names)
        reader._validate_metadata(self.name, record.payload)
        if reader._artifacts:
            if record.payload is not None and not isinstance(record.payload, Mapping):
                raise InvalidPackage(f"Stage {self.name!r} requires an object payload")
            roles = {name: name for name in record.files}
            record.payload = {**(record.payload or {}), "outputs": roles}

    def _validate_result(self, result: StageResult) -> None:
        if "outputs" in result.metadata:
            raise InvalidPackage("Stage metadata reserves the outputs key")
        reader = self.result
        if result._package is not None and result._package is not reader:
            raise InvalidPackage(f"Expected {reader.__name__}, got {result._package.__name__}")
        reader._validate_outputs(self.name, result.outputs, external=result.external_outputs)
        reader._validate_metadata(self.name, result.metadata)
