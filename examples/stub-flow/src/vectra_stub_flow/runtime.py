"""Resolve stage inputs and publish stub tool results under their RTL release."""

from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar, TypeAlias, TypeVar

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import JSON, LocalRecord, Record, Ref
from vectra.api.rtl import RtlPackage, SourceList

from .packages import StageName, ToolPackage

InputPackage: TypeAlias = RtlPackage | ToolPackage
PackageT = TypeVar("PackageT", bound=InputPackage)


def _package_stage(package_type: type[PackageT]) -> StageName:
    return package_type.stage if issubclass(package_type, ToolPackage) else StageName.RTL


@dataclass(frozen=True)
class MacroInput:
    """Physical files of a resolved hard macro available to a stage."""

    ref: Ref
    liberty: Path
    lef: Path
    gds: Path | None = None

    @property
    def files(self) -> dict[str, Path]:
        paths: tuple[Path, ...] = (self.liberty, self.lef)
        if self.gds is not None:
            paths = (*paths, self.gds)
        return {path.name: path for path in paths}


@dataclass(frozen=True)
class StageContext(ABC):
    """Declare one stage and hold its resolved inputs during execution."""

    result: ClassVar[type[ToolPackage]]
    parents: ClassVar[tuple[type[InputPackage], ...]]

    _catalog: Catalog
    rtl_ref: Ref
    upstream: Mapping[StageName, InputPackage]
    stage_dependencies: tuple[Record, ...]
    lockfile: Path

    def upstream_package(self, package_type: type[PackageT]) -> PackageT:
        """Return the upstream package as the requested typed wrapper."""
        name = _package_stage(package_type)
        package = self.upstream.get(name)
        if not isinstance(package, package_type):
            raise InvalidPackage(f"Stage context does not contain upstream {name.value!r}")
        return package

    @property
    def rtl_sources(self) -> SourceList | None:
        """The RTL source list consumed by this stage, when applicable."""
        return None

    @property
    def macro_inputs(self) -> tuple[MacroInput, ...] | None:
        """The physical inputs for stages that use macro layouts."""
        return None

    @abstractmethod
    def run(self, directory: Path) -> dict[str, Path]:
        """Use the stage's inputs and return output names with their paths."""

    @cached_property
    def _metadata(self) -> dict[str, JSON]:
        metadata: dict[str, JSON] = {
            "stage": self.result.stage.value,
            "rtl_anchor": str(self.rtl_ref),
            "upstream": {
                name.value: _input_summary(package) for name, package in self.upstream.items()
            },
            "stage_dependencies": {
                package.ref.package_name: _input_summary(package)
                for package in self.stage_dependencies
            },
        }
        sources = self.rtl_sources
        if sources is not None:
            metadata["sources"] = [path.name for path in sources.files]
        macros = self.macro_inputs
        if macros is not None:
            metadata["macros"] = {
                f"{macro.ref.namespace}.{macro.ref.component}": _input_summary(macro)
                for macro in macros
            }
        return metadata

    def _write_stub_outputs(
        self, directory: Path, **tool_inputs: Path | tuple[Path, ...]
    ) -> dict[str, Path]:
        """Write a JSON receipt for each declared stub output."""
        inputs = {
            name: value.name if isinstance(value, Path) else [path.name for path in value]
            for name, value in tool_inputs.items()
        }
        receipt = {**self._metadata, "tool_inputs": inputs}
        outputs = self.result.output_names(self.rtl_ref.component)
        files = {name: directory / name for name in outputs}
        for name, path in files.items():
            path.write_text(
                json.dumps({**receipt, "output": name}, sort_keys=True), encoding="utf-8"
            )
        return files


StageT = TypeVar("StageT", bound=StageContext)


def _stage_context(catalog: Catalog, recipe: PackageRecipe, stage: type[StageT]) -> StageT:
    parents = {_package_stage(parent): parent for parent in stage.parents}
    if recipe.upstream.keys() != parents.keys():
        expected = tuple(name.value for name in parents)
        raise InvalidPackage(
            f"Stage {stage.result.stage.value!r} requires upstream stages {expected}"
        )
    dependencies = recipe.dependency_packages(catalog)
    packages: dict[StageName, InputPackage] = {}
    for name, parent in parents.items():
        value = recipe.upstream[name]
        ref = value if isinstance(value, Ref) else Ref(value)
        packages[name] = parent(dependencies[ref])
    roots = {
        package.ref if isinstance(package, RtlPackage) else package.rtl_ref
        for package in packages.values()
    }
    if len(roots) != 1:
        raise InvalidPackage("Stage inputs come from different RTL releases")
    own_inputs = tuple(dependencies[Ref(value)] for value in recipe.requires_packages)
    return stage(catalog, roots.pop(), packages, own_inputs, recipe.lockfile)


def _input_summary(package: InputPackage | Record | MacroInput) -> dict[str, JSON]:
    return {
        "ref": str(package.ref),
        "files": {
            name: hashlib.sha256(path.read_bytes()).hexdigest()
            for name, path in package.files.items()
        },
    }


def publish_stage(catalog: Catalog, recipe: PackageRecipe, stage: type[StageContext]) -> Record:
    context = _stage_context(catalog, recipe, stage)
    metadata = context._metadata
    requirements = tuple(
        package.ref for package in (*context.upstream.values(), *context.stage_dependencies)
    )
    rtl = context.rtl_ref
    output = context.result.stage.ref(rtl.namespace, rtl.component, version=rtl.version)
    with TemporaryDirectory(prefix="vectra-stub-stage-") as temporary:
        files = context.run(Path(temporary))
        record = LocalRecord(output, metadata, files=files)
        return recipe.publish(catalog, record=record, dependencies=requirements)


def lint_stage(
    catalog: Catalog, recipe: PackageRecipe, stage: type[StageContext]
) -> dict[str, JSON]:
    """Describe the same inputs that a stage would use for publication."""
    return _stage_context(catalog, recipe, stage)._metadata
