"""Resolve stage inputs and publish stub tool results under their RTL release."""

from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar, TypeAlias, TypeVar

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import JSON, LocalRecord, Record, Ref
from vectra.api.rtl import RtlPackage

from .packages import StageName, ToolPackage

InputPackage: TypeAlias = RtlPackage | ToolPackage
ExtraInputs: TypeAlias = tuple[dict[str, JSON], tuple[Ref, ...]]
PackageT = TypeVar("PackageT", bound=InputPackage)


def _package_stage(package_type: type[PackageT]) -> StageName:
    return package_type.stage if issubclass(package_type, ToolPackage) else StageName.RTL


@dataclass(frozen=True)
class StageContext(ABC):
    """Declare one stage and hold its resolved inputs during execution."""

    result: ClassVar[type[ToolPackage]]
    parents: ClassVar[tuple[type[InputPackage], ...]]

    _catalog: Catalog
    rtl_ref: Ref
    upstream: Mapping[StageName, InputPackage]
    stage_dependencies: tuple[Record, ...]
    lockfile: Path | None

    def upstream_package(self, package_type: type[PackageT]) -> PackageT:
        """Return the upstream package as the requested typed wrapper."""
        name = _package_stage(package_type)
        package = self.upstream.get(name)
        if not isinstance(package, package_type):
            raise InvalidPackage(f"Stage context does not contain upstream {name.value!r}")
        return package

    def prepare(self) -> ExtraInputs:
        """Return additional tool inputs and their exact package references."""
        return {}, ()

    @abstractmethod
    def run(self, directory: Path, report: Mapping[str, JSON]) -> dict[str, Path]:
        """Run this stage and return each output name and its local path."""

    def _write_stub_outputs(self, directory: Path, report: Mapping[str, JSON]) -> dict[str, Path]:
        """Write a receipt for each declared output of this stub stage."""
        outputs = self.result.output_names(self.rtl_ref.component)
        files = {name: directory / name for name in outputs}
        for name, path in files.items():
            path.write_text(
                json.dumps({**report, "output": name}, sort_keys=True), encoding="utf-8"
            )
        return files


def _stage_context(
    catalog: Catalog, recipe: PackageRecipe, stage: type[StageContext], *, locked: bool = True
) -> StageContext:
    parents = {_package_stage(parent): parent for parent in stage.parents}
    if recipe.upstream.keys() != parents.keys():
        expected = tuple(name.value for name in parents)
        raise InvalidPackage(
            f"Stage {stage.result.stage.value!r} requires upstream stages {expected}"
        )
    dependencies = recipe.dependency_packages(catalog, locked=locked)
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
    return stage(catalog, roots.pop(), packages, own_inputs, recipe.lockfile if locked else None)


def input_summary(
    package: InputPackage | Record, files: Mapping[str, Path] | None = None
) -> dict[str, JSON]:
    paths = package.files if files is None else files
    return {
        "ref": str(package.ref),
        "files": {
            name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in paths.items()
        },
    }


def _stage_report(context: StageContext) -> tuple[dict[str, JSON], tuple[Ref, ...]]:
    report: dict[str, JSON] = {
        "stage": context.result.stage.value,
        "rtl_anchor": str(context.rtl_ref),
        "upstream": {
            name.value: input_summary(package) for name, package in context.upstream.items()
        },
        "stage_dependencies": {
            package.ref.package_name: input_summary(package)
            for package in context.stage_dependencies
        },
    }
    requirements = tuple(
        package.ref for package in (*context.upstream.values(), *context.stage_dependencies)
    )
    extra, refs = context.prepare()
    report.update(extra)
    return report, (*requirements, *refs)


def lock_stage(catalog: Catalog, recipe: PackageRecipe, stage: type[StageContext]) -> Path:
    """Resolve the inputs a stage will use and write its project lockfile."""
    context = _stage_context(catalog, recipe, stage, locked=False)
    _, requirements = _stage_report(context)
    return recipe.create_lockfile(catalog, dependencies=requirements)


def publish_stage(catalog: Catalog, recipe: PackageRecipe, stage: type[StageContext]) -> Record:
    context = _stage_context(catalog, recipe, stage)
    report, requirements = _stage_report(context)
    rtl = context.rtl_ref
    output = context.result.stage.ref(rtl.namespace, rtl.component, version=rtl.version)
    with TemporaryDirectory(prefix="vectra-stub-stage-") as temporary:
        files = context.run(Path(temporary), report)
        record = LocalRecord(output, report, files=files)
        return recipe.publish(catalog, record=record, dependencies=requirements)


def lint_stage(
    catalog: Catalog, recipe: PackageRecipe, stage: type[StageContext]
) -> dict[str, JSON]:
    """Describe the same inputs that a stage would use for publication."""
    context = _stage_context(catalog, recipe, stage)
    report, _ = _stage_report(context)
    return report
