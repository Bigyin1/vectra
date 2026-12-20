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
        from ..._internal.packages.metadata import result_schema

        if not isinstance(self.result, type) or not issubclass(self.result, Package):
            raise InvalidPackage(f"Stage {self.name!r} requires a Package subclass")
        result_schema(getattr(self.result, "schema_version", None), self.result.__name__)
        if not issubclass(self.context, StageContext):
            raise InvalidPackage(f"Stage {self.name!r} requires a StageContext subclass")
        if not self.name:
            raise InvalidPackage("Empty stage name")

    def _transform(self, context: ContextT, directory: Path) -> StageResult:
        """Run the transformation in its declared context."""
        if self.run is None or not isinstance(context, self.context):
            raise InvalidPackage(f"Cannot execute {self.name} with {type(context).__name__}")
        with timed(f"Running {self.name} in {directory}", logger=logging.getLogger(__name__)):
            return self.run(context, directory)

    def _prepare_files(self, record: PackageInput, *, generated: bool) -> None:
        """Keep declared paths and assign filenames to generated artifact roles."""
        if not generated and self.run is not None:
            raise InvalidPackage(
                f"Stage {self.name!r} has a transformation. "
                "Pass a prepared result to ctx.publish(result)"
            )
        self.result._validate_outputs(
            self.name, record.files, record.payload, record.external_names
        )
        if not self.result._artifacts:
            return
        if record.payload is not None and not isinstance(record.payload, Mapping):
            raise InvalidPackage(f"Stage {self.name!r} requires an object payload")
        if record.payload and "outputs" in record.payload:
            raise InvalidPackage("Stage metadata reserves the outputs key")
        if not generated:
            return
        roles = _filenames(record.files)
        record.files = {roles[role]: path for role, path in record.files.items()}
        record.external_names = frozenset(roles[role] for role in record.external_names)
        record.payload = {**(record.payload or {}), "outputs": roles}


def _filenames(outputs: Mapping[str, Path]) -> dict[str, str]:
    """Preserve explicit relative paths and disambiguate duplicate basenames."""
    qualify = len({path.name for path in outputs.values()}) != len(outputs)
    names = {
        role: role if "/" in role else f"{role}/{path.name}" if qualify else path.name
        for role, path in outputs.items()
    }
    if len(set(names.values())) != len(names):
        raise InvalidPackage("Conflicting artifact paths in stage result")
    return names
