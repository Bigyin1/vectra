"""Run and publish DFT and backend stages under their upstream RTL release."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import ClassVar, TypeAlias, TypeVar

from vectra import get_logger, timed
from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import JSON, Record, Ref
from vectra.api.rtl import RtlPackage
from vectra.api.stages import StagePins

from .packages import OutputKind, StageName, ToolPackage

InputPackage: TypeAlias = RtlPackage | ToolPackage
PackageT = TypeVar("PackageT", bound=InputPackage)
log = get_logger(__name__)


class StageRecipe(PackageRecipe):
    """Publish a stage result with the coordinates of its checked-in recipe."""

    track_sources = True


def _package_stage(package_type: type[PackageT]) -> StageName:
    return package_type.stage if issubclass(package_type, ToolPackage) else StageName.RTL


@dataclass(frozen=True)
class StageSettings:
    config: VectraConfig = field(default_factory=VectraConfig)
    path: Path = Path("vectra.lock")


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
    settings: StageSettings = field(default_factory=StageSettings, kw_only=True)

    @property
    def macro_selections(self) -> Mapping[str, StagePins]:
        return {}

    def upstream_package(self, package_type: type[PackageT]) -> PackageT:
        """Return the upstream package as the requested typed wrapper."""
        name = _package_stage(package_type)
        package = self.upstream.get(name)
        if not isinstance(package, package_type):
            raise InvalidPackage(f"Stage context does not contain upstream {name.value!r}")
        return package

    @abstractmethod
    def run(self, directory: Path) -> dict[OutputKind, Path]:
        """Produce output files and return their roles and paths."""

    def _checked_outputs(self, directory: Path) -> dict[OutputKind, Path]:
        label = f"Running {self.result.stage.value} for RTL release {self.rtl_ref}"
        with timed(label, logger=log):
            log.debug("Stage output directory: %s", directory)
            outputs = self.run(directory)
            self._validate_outputs(outputs)
        return outputs

    def _validate_outputs(self, outputs: Mapping[OutputKind, Path]) -> None:
        missing = self.result.required_outputs.difference(outputs)
        if missing:
            names = ", ".join(sorted(role.value for role in missing))
            raise InvalidPackage(f"Stage {self.result.stage.value!r} is missing outputs: {names}")
        for role, path in outputs.items():
            if role in self.result.external_outputs:
                if not path.is_absolute():
                    raise InvalidPackage(
                        f"External output {role.value!r} requires an absolute path"
                    )
            elif not path.expanduser().is_file():
                raise InvalidPackage(f"Output {role.value!r} is not a regular file: {path}")
        log.info("Validated %d outputs from %s", len(outputs), self.result.stage.value)

    def _extra_input_metadata(self) -> dict[str, JSON]:
        """Add stage-specific fields to the lint and publication reports."""
        return {}

    @cached_property
    def _metadata(self) -> dict[str, JSON]:
        return {
            "stage": self.result.stage.value,
            "rtl_anchor": str(self.rtl_ref),
            "upstream": {
                name.value: input_summary(package.ref, package.files)
                for name, package in self.upstream.items()
            },
            "stage_dependencies": {
                package.ref.package_name: input_summary(package.ref, package.files)
                for package in self.stage_dependencies
            },
            **self._extra_input_metadata(),
        }

    def _write_stub_outputs(
        self, outputs: dict[OutputKind, Path], **tool_inputs: Path | tuple[Path | str, ...]
    ) -> dict[OutputKind, Path]:
        """Write a JSON receipt to each path chosen by the stub stage."""
        inputs: dict[str, JSON] = {}
        for name, value in tool_inputs.items():
            if isinstance(value, Path):
                inputs[name] = value.name
            else:
                inputs[name] = [item.name if isinstance(item, Path) else item for item in value]
        receipt = {"stage": self.result.stage.value, "tool_inputs": inputs}
        for path in outputs.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({**receipt, "output": path.name}, sort_keys=True),
                encoding="utf-8",
            )
        return outputs


StageT = TypeVar("StageT", bound=StageContext)


def _stage_context(
    catalog: Catalog, recipe: PackageRecipe, stage: type[StageT], settings: StageSettings
) -> StageT:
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
    return stage(catalog, roots.pop(), packages, own_inputs, recipe.lockfile, settings=settings)


def input_summary(ref: Ref, file_names: Iterable[str]) -> dict[str, JSON]:
    """Report a package reference and its file names without opening the files."""
    return {"ref": str(ref), "files": tuple(sorted(file_names))}


def _recipe_stage(recipe: PackageRecipe) -> str | None:
    stage = recipe.stage
    return stage.value if isinstance(stage, StageName) else stage


def run_stage(
    catalog: Catalog,
    recipe: PackageRecipe,
    stage: type[StageContext],
    *,
    publish: bool = False,
    settings: StageSettings | None = None,
) -> dict[str, JSON]:
    """Run a stage and keep its files locally, or publish its result on request."""
    expected = stage.result.stage.value
    actual = _recipe_stage(recipe)
    if actual != expected:
        raise InvalidPackage(f"Expected stage {expected!r}, got {actual!r}")
    context = _stage_context(catalog, recipe, stage, settings or StageSettings())
    for name, pins in context.macro_selections.items():
        log.info("Resolved physical inputs for %s: %s", name, pins.stages)
    if publish:
        return _publish_stage(recipe, context).to_dict()

    build_root = recipe.lockfile.parent / ".build"
    build_root.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix=f"{expected}-", dir=build_root))
    outputs = context._checked_outputs(directory)
    return {
        "stage": expected,
        "outputs": {role.value: str(path) for role, path in outputs.items()},
    }


def _stage_outputs(
    outputs: dict[OutputKind, Path], package_type: type[ToolPackage]
) -> tuple[dict[str, str], dict[str, Path], frozenset[str]]:
    qualify = len({path.name for path in outputs.values()}) != len(outputs)
    roles = {
        kind.value: f"{kind.value}/{path.name}" if qualify else path.name
        for kind, path in outputs.items()
    }
    files = {roles[kind.value]: path for kind, path in outputs.items()}
    external_names = frozenset(
        roles[kind.value] for kind in package_type.external_outputs if kind in outputs
    )
    return roles, files, external_names


def _publish_stage(recipe: PackageRecipe, context: StageContext) -> Record:
    requirements = tuple(
        package.ref for package in (*context.upstream.values(), *context.stage_dependencies)
    )
    with TemporaryDirectory(prefix="vectra-stub-stage-") as temporary:
        directory = Path(temporary)
        outputs = context._checked_outputs(directory)
        roles, files, external_names = _stage_outputs(outputs, context.result)
        if any(files[name].is_relative_to(directory) for name in external_names):
            raise InvalidPackage(
                "External outputs must be stored outside the stage's temporary directory"
            )
        return recipe.publish(
            context._catalog,
            files=files,
            payload={"outputs": roles},
            external_names=external_names,
            dependencies=requirements,
            macro_selections=context.macro_selections,
        )


def lint_stage(
    catalog: Catalog,
    recipe: PackageRecipe,
    *stages: type[StageContext],
    settings: StageSettings | None = None,
) -> dict[str, JSON]:
    """Describe inputs of the recipe if its stage is supported by the caller."""
    name = _recipe_stage(recipe)
    for stage in stages:
        if name == stage.result.stage.value:
            return _stage_context(catalog, recipe, stage, settings or StageSettings())._metadata
    raise InvalidPackage(f"Stage {name!r} is not available in this CLI")
