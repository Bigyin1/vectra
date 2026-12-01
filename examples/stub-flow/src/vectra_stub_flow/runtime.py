"""Resolve stage inputs and publish stub tool results under their RTL release."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Generic, TypeAlias, TypeVar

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
class StageContext:
    """Resolved package inputs for one downstream stage invocation."""

    _catalog: Catalog
    stage: StageName
    rtl_ref: Ref
    upstream: Mapping[StageName, InputPackage]
    stage_dependencies: tuple[Record, ...]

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


ContextT = TypeVar("ContextT", bound=StageContext)


@dataclass(frozen=True)
class Stage(Generic[ContextT]):
    """Declare the upstream packages, context and execution function for a tool stage."""

    result: type[ToolPackage]
    parents: tuple[type[InputPackage], ...]
    context_type: type[ContextT]
    run: Callable[[ContextT, Path, Mapping[str, JSON]], dict[str, Path]]


def _stage_context(catalog: Catalog, recipe: PackageRecipe, stage: Stage[ContextT]) -> ContextT:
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
    return stage.context_type(catalog, stage.result.stage, roots.pop(), packages, own_inputs)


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
        "stage": context.stage.value,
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


def write_stub_outputs(
    directory: Path, outputs: tuple[str, ...], report: Mapping[str, JSON]
) -> dict[str, Path]:
    """Write receipts with tool-style filenames so callers can verify every input handoff."""
    files = {name: directory / name for name in outputs}
    for name, path in files.items():
        path.write_text(json.dumps({**report, "output": name}, sort_keys=True), encoding="utf-8")
    return files


def publish_stage(catalog: Catalog, recipe: PackageRecipe, stage: Stage[ContextT]) -> Record:
    context = _stage_context(catalog, recipe, stage)
    report, requirements = _stage_report(context)
    rtl = context.rtl_ref
    output = context.stage.ref(rtl.namespace, rtl.component, version=rtl.version)
    with TemporaryDirectory(prefix="vectra-stub-stage-") as temporary:
        files = stage.run(context, Path(temporary), report)
        record = LocalRecord(output, report, files=files)
        return recipe.publish(catalog, record=record, dependencies=requirements)


def lint_stage(catalog: Catalog, recipe: PackageRecipe, stage: Stage[ContextT]) -> dict[str, JSON]:
    """Describe the same inputs that a stage would use for publication."""
    context = _stage_context(catalog, recipe, stage)
    report, _ = _stage_report(context)
    return report
