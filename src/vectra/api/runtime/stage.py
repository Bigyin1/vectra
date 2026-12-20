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
from .context import StageContext

if TYPE_CHECKING:
    from ..._internal.publication import PackageInput
    from ..recipes import PackageRecipe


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
        self._schema_version()
        if not issubclass(self.context, StageContext):
            raise InvalidPackage(f"Stage {self.name!r} requires a StageContext subclass")
        if not self.name:
            raise InvalidPackage("Empty stage name")

    def _schema_version(self) -> str:
        from ..._internal.packages.metadata import result_schema

        if not isinstance(self.result, type) or not issubclass(self.result, Package):
            raise InvalidPackage(f"Stage {self.name!r} requires a Package subclass")
        return result_schema(getattr(self.result, "schema_version", None), self.result.__name__)

    def _transform(self, context: ContextT, directory: Path) -> StageResult:
        """Run the transformation in its declared context."""
        if self.run is None or not isinstance(context, self.context):
            raise InvalidPackage(f"Cannot execute {self.name} with {type(context).__name__}")
        with timed(f"Running {self.name} in {directory}", logger=logging.getLogger(__name__)):
            return self.run(context, directory)

    def _validate_declared(self, record: PackageInput) -> None:
        """Publish the files declared in the recipe with their original names."""
        if self.run is not None:
            raise InvalidPackage(
                f"Stage {self.name!r} has a transformation. "
                "Pass a prepared result to ctx.publish(result)"
            )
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

    def _external_roles(self, result: StageResult) -> frozenset[str]:
        return self.result.external_outputs.intersection(result.outputs) | result.external_outputs

    def _prepare_result(self, recipe: PackageRecipe, result: StageResult) -> PackageInput:
        """Translate artifact roles to package filenames once, retaining external paths."""
        external = self._external_roles(result)
        if not self.result._artifacts:
            return recipe._publication_input(
                result.metadata or None, files=result.outputs, external_names=external
            )
        outputs = result.outputs
        qualify = len({path.name for path in outputs.values()}) != len(outputs)
        roles = {
            role: f"{role}/{path.name}" if qualify else path.name for role, path in outputs.items()
        }
        return recipe._publication_input(
            {**result.metadata, "outputs": roles},
            files={roles[role]: path for role, path in outputs.items()},
            external_names=frozenset(roles[role] for role in external),
        )
