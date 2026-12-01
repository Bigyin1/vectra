"""Resolve stage inputs and publish stub tool results under their RTL release."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypeAlias

from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import JSON, LocalRecord, Record, Ref
from vectra.api.rtl import RtlPackage

from .packages import StageName, ToolPackage

InputPackage: TypeAlias = RtlPackage | ToolPackage
ExtraInputs: TypeAlias = tuple[dict[str, JSON], tuple[Ref, ...]]


@dataclass(frozen=True)
class Stage:
    result: type[ToolPackage]
    parents: tuple[type[InputPackage], ...]
    prepare: Callable[[Catalog, Ref], ExtraInputs] | None = None


def _stage_inputs(
    catalog: Catalog, recipe: PackageRecipe, stage: Stage
) -> tuple[Ref, dict[StageName, InputPackage], tuple[Record, ...]]:
    parents = {
        parent.stage if issubclass(parent, ToolPackage) else StageName.RTL: parent
        for parent in stage.parents
    }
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
    return roots.pop(), packages, own_inputs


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


def _stage_report(
    catalog: Catalog, recipe: PackageRecipe, stage: Stage
) -> tuple[Ref, dict[str, JSON], tuple[Ref, ...]]:
    rtl, inputs, own_inputs = _stage_inputs(catalog, recipe, stage)
    report: dict[str, JSON] = {
        "stage": stage.result.stage.value,
        "rtl_anchor": str(rtl),
        "upstream": {name.value: input_summary(package) for name, package in inputs.items()},
        "stage_dependencies": {
            package.ref.package_name: input_summary(package) for package in own_inputs
        },
    }
    requirements = tuple(package.ref for package in (*inputs.values(), *own_inputs))
    if stage.prepare is not None:
        extra, refs = stage.prepare(catalog, rtl)
        report.update(extra)
        requirements += refs
    return rtl, report, requirements


def _run_tool_stub(
    directory: Path, outputs: tuple[str, ...], report: Mapping[str, JSON]
) -> dict[str, Path]:
    """Write receipts with tool-style filenames so callers can verify every input handoff."""
    files = {name: directory / name for name in outputs}
    for name, path in files.items():
        path.write_text(json.dumps({**report, "output": name}, sort_keys=True), encoding="utf-8")
    return files


def publish_stage(catalog: Catalog, recipe: PackageRecipe, stage: Stage) -> Record:
    rtl, report, requirements = _stage_report(catalog, recipe, stage)
    result = stage.result
    output = result.stage.ref(rtl.namespace, rtl.component, version=rtl.version)
    outputs = result.output_names(rtl.component)
    with TemporaryDirectory(prefix="vectra-stub-stage-") as temporary:
        files = _run_tool_stub(Path(temporary), outputs, report)
        record = LocalRecord(output, report, files=files)
        return recipe.publish(catalog, record=record, dependencies=requirements)


def lint_stage(catalog: Catalog, recipe: PackageRecipe, stage: Stage) -> dict[str, JSON]:
    """Describe the same inputs that a stage would use for publication."""
    _, report, _ = _stage_report(catalog, recipe, stage)
    return report
