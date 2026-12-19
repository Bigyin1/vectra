"""A flow declares transformations separately from project recipes."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, TypeAlias

from typing_extensions import TypeVar

from ... import timed
from ..errors import InvalidPackage
from ..package import Package
from ..records import JSON, Record

if TYPE_CHECKING:
    from ..._internal.packages.graph import Graph
    from ..._internal.publication.inputs import PackageInput
    from ..records import Ref
    from .stage import StageContext


InputPackage: TypeAlias = Record | Package
ResultT_co = TypeVar("ResultT_co", bound=InputPackage, default=InputPackage, covariant=True)


def check_contract(package: InputPackage, contract: type) -> None:
    """A versioned base reader may require a different major from its producer."""
    if contract is type(package) or not issubclass(contract, Package):
        return
    if isinstance(package, Package) and hasattr(contract, "schema_version"):
        contract.check_schema(package._record)


# Lookup by result type erases the invocation context of a producer.
ContextT = TypeVar("ContextT", bound="StageContext", default=Any)


@dataclass(frozen=True)
class StageResult:
    """Files produced by a tool and result-specific JSON metadata."""

    outputs: Mapping[str, Path]
    metadata: Mapping[str, JSON] = field(default_factory=dict)

    external_outputs: frozenset[str] = field(default=frozenset(), kw_only=True)
    _origin: object | None = field(default=None, repr=False, compare=False, kw_only=True)
    _package: type[Package] | None = field(default=None, repr=False, kw_only=True)

    def __post_init__(self) -> None:
        if self.external_outputs - self.outputs.keys():
            raise InvalidPackage("External outputs must be declared in the result")
        if any(not isinstance(key, str) or not key for key in self.outputs):
            raise InvalidPackage("Stage outputs require non-empty string roles")


@dataclass(frozen=True, eq=False)
class Stage(Generic[ResultT_co, ContextT]):
    """A named producer. Input types describe contracts, independent of versions."""

    name: str
    result: type[ResultT_co]
    context: type[ContextT]
    inputs: tuple[type, ...] = ()
    run: Callable[[ContextT, Path], StageResult] | None = None
    check_input: Callable[[InputPackage], None] | None = None

    def __post_init__(self) -> None:
        from .stage import StageContext

        self._schema_version()
        if not issubclass(self.context, StageContext):
            raise InvalidPackage(f"Stage {self.name!r} requires a StageContext subclass")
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
        check_contract(package, self.result)

    def _schema_version(self) -> str | None:
        from ..._internal.packages.metadata import result_schema

        if self.result is Record:
            return None
        return result_schema(getattr(self.result, "schema_version", None), self.result.__name__)

    @property
    def _reader(self) -> type[Package]:
        """The raw identity stage has no extra file or metadata constraints."""
        return self.result if issubclass(self.result, Package) else Package

    @property
    def _requires_sources(self) -> bool:
        return self._reader._source_policy == "required"

    @property
    def _with_sources(self) -> bool:
        return self._reader._source_policy != "none"

    def _load(self, graph: Graph, ref: Ref) -> InputPackage:
        """Read a direct input or component primary under the result's source policy."""
        if self._with_sources and graph.info(ref).has_source:
            record = graph.get((ref,), with_sources=True)[0]
        else:
            record = graph.artifact(ref)
        if record.stage is not None:
            return self._wrap(record)
        if not record.is_primary:
            raise InvalidPackage(f"Expected primary input for {self.name}, got {ref}")
        return self.result(record) if issubclass(self.result, Package) else record

    def _wrap(self, record: Record) -> Package:
        """Check the concrete producer identity before checking its schema."""
        if record.stage != self.name or not issubclass(self.result, Package):
            raise InvalidPackage(f"{record.ref} is not a result of stage {self.name!r}")
        return self.result(record)

    def _transform(self, context: ContextT, directory: Path) -> StageResult:
        """Run the transformation in its declared context."""
        if context.definition is not self:
            raise InvalidPackage(f"Expected context for {self.name}, got {context.definition.name}")
        if self.run is None or not isinstance(context, self.context):
            raise InvalidPackage(f"Cannot execute {self.name} with {type(context).__name__}")
        with timed(f"Running {self.name} in {directory}", logger=logging.getLogger(__name__)):
            return self.run(context, directory)

    def _validate_declared(self, record: PackageInput) -> None:
        """Publish the files declared in the recipe with their original names."""
        reader = self.result
        if not issubclass(reader, Package):
            return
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
        reader = self._reader
        if result._package is not None and result._package is not reader:
            raise InvalidPackage(f"Expected {reader.__name__}, got {result._package.__name__}")
        reader._validate_outputs(self.name, result.outputs, external=result.external_outputs)
        reader._validate_metadata(self.name, result.metadata)
