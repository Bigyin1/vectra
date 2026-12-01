"""Validated RTL metadata and module declarations."""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Literal

import yaml  # type: ignore[import-untyped]
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from simpleeval import SimpleEval  # type: ignore[import-untyped]
from typing_extensions import Self

from ..api.errors import InvalidPackage

_Name = Annotated[str, StringConstraints(min_length=1)]


class _YamlModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RtlConfiguration(_YamlModel):
    kind: Literal["soft-ip", "hard-macro"]
    top: _Name | None = None
    targets: list[_Name] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_macro_top(self) -> Self:
        if self.kind == "hard-macro" and self.top is None:
            raise ValueError("A hard macro requires a fixed RTL top")
        return self

    @classmethod
    def from_payload(cls, payload: object) -> RtlConfiguration | None:
        if not isinstance(payload, Mapping) or "rtl" not in payload:
            return None
        value = payload["rtl"]
        # Installed records freeze JSON objects and arrays.
        if isinstance(value, Mapping) and isinstance(value.get("targets"), tuple):
            value = dict(value)
            value["targets"] = list(value["targets"])
        try:
            return cls.model_validate(value)
        except ValidationError as error:
            raise InvalidPackage(f"Invalid RTL package configuration: {error}") from error

    def select(
        self, top: str | None, targets: frozenset[str] | None, *, local: bool = False
    ) -> tuple[str | None, frozenset[str]]:
        name = self.top if top is None else top
        selected = frozenset(self.targets) if targets is None else targets
        if (
            not local
            and self.kind == "hard-macro"
            and (name, selected) != (self.top, frozenset(self.targets))
        ):
            raise InvalidPackage(
                f"Hard macro fixes RTL top {self.top!r} and targets {self.targets}"
            )
        return name, selected


class _PathPattern(_YamlModel):
    path: _Name | None = None
    regex: _Name | None = None
    when: str | None = None

    @model_validator(mode="after")
    def require_one_pattern(self) -> Self:
        if (self.path is None) == (self.regex is None):
            raise ValueError("Specify one of path or regex")
        return self


class _Define(_YamlModel):
    value: _Name = Field(alias="def")
    when: str | None = None


class ExternalImport(_YamlModel):
    name: _Name
    imports: list[_Name] = Field(min_length=1)
    targets: list[_Name] | None = None


class _Dependencies(_YamlModel):
    local: list[_Name] = Field(default_factory=list)
    external: list[ExternalImport] = Field(default_factory=list)


class Module(_YamlModel):
    exported: bool = False
    testbench: bool = False
    rtl_src: list[_Name | _PathPattern] = Field(default_factory=list)
    pkg_src: list[_Name | _PathPattern] = Field(default_factory=list)
    model_src: list[_Name | _PathPattern] = Field(
        default_factory=list, validation_alias=AliasChoices("model_src", "modesl_src")
    )
    incdirs: list[_Name | _PathPattern] = Field(default_factory=list)
    defines: list[_Name | _Define] = Field(default_factory=list)
    deps: _Dependencies = Field(default_factory=_Dependencies)


class _ModuleFile(_YamlModel):
    modules: dict[_Name, Module]


def load_modules(root: Path) -> dict[str, tuple[Path, Module]]:
    modules: dict[str, tuple[Path, Module]] = {}
    filenames = {f"{stem}.{suffix}" for stem in ("module", "modules") for suffix in ("yaml", "yml")}
    for path in sorted(root.rglob("*.y*ml")):
        if path.name not in filenames or ".git" in path.relative_to(root).parts:
            continue
        data = _read_module_file(path, root)
        for name, module in data.modules.items():
            if name in modules:
                raise InvalidPackage(
                    f"Duplicate RTL module {name!r} in {modules[name][0]} and {path}"
                )
            modules[name] = (path, module)
    return modules


def _read_module_file(path: Path, root: Path) -> _ModuleFile:
    if not path.resolve().is_relative_to(root):
        raise InvalidPackage(f"Module declaration escapes the source tree: {path}")
    try:
        return _ModuleFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise InvalidPackage(f"Invalid RTL module file {path}: {error}") from error


_CONDITION_NODES = (
    ast.Expression,
    ast.Name,
    ast.Load,
    ast.UnaryOp,
    ast.Not,
    ast.BoolOp,
    ast.And,
    ast.Or,
)


def _enabled(when: str | None, targets: frozenset[str], manifest: Path) -> bool:
    if when is None:
        return True
    try:
        expression = ast.parse(when.strip(), mode="eval")
        if any(not isinstance(node, _CONDITION_NODES) for node in ast.walk(expression)):
            raise ValueError("Use target names, parentheses, and/or/not")
        evaluator = SimpleEval(
            operators={ast.Not: operator.not_},
            functions={},
            names={
                node.id: node.id in targets
                for node in ast.walk(expression)
                if isinstance(node, ast.Name)
            },
        )
        return bool(evaluator.eval(when, previously_parsed=expression.body))
    except (SyntaxError, ValueError) as error:
        raise InvalidPackage(f"Invalid target condition {when!r} in {manifest}: {error}") from error


def _matches(value: _PathPattern, manifest: Path) -> tuple[list[Path], bool]:
    directory = manifest.parent
    if value.regex is not None:
        pattern = re.compile(value.regex)
        paths = (
            path for path in directory.rglob("*") if ".git" not in path.relative_to(directory).parts
        )
        return sorted(
            path for path in paths if pattern.fullmatch(path.relative_to(directory).as_posix())
        ), False
    assert value.path is not None  # noqa: S101 - validated by _PathPattern
    if Path(value.path).is_absolute():
        raise ValueError("Source paths must be relative to the module file")
    if not any(char in value.path for char in "*?["):
        return [directory / value.path], True
    return sorted(directory.glob(value.path)), False


def source_paths(
    entries: list[_Name | _PathPattern],
    manifest: Path,
    root: Path,
    targets: frozenset[str],
    *,
    directories: bool = False,
) -> tuple[Path, ...]:
    paths = []
    for entry in entries:
        value = _PathPattern(path=entry) if isinstance(entry, str) else entry
        if not _enabled(value.when, targets, manifest):
            continue
        try:
            matches, literal = _matches(value, manifest)
        except (ValueError, re.error, OSError) as error:
            raise InvalidPackage(
                f"Invalid source pattern {value} in {manifest}: {error}"
            ) from error
        paths.extend(
            _checked_paths(matches, root, manifest, directories=directories, literal=literal)
        )
    return tuple(paths)


def _checked_paths(
    matches: list[Path], root: Path, manifest: Path, *, directories: bool, literal: bool
) -> list[Path]:
    paths = []
    for match in matches:
        path = match.resolve()
        if not path.is_relative_to(root):
            raise InvalidPackage(f"Source path escapes the source tree in {manifest}: {match}")
        exists = path.is_dir() if directories else path.is_file()
        if exists:
            paths.append(path)
        elif literal:
            raise InvalidPackage(f"Missing source path in {manifest}: {match}")
    return paths


def source_defines(module: Module, manifest: Path, targets: frozenset[str]) -> tuple[str, ...]:
    return tuple(
        entry if isinstance(entry, str) else entry.value
        for entry in module.defines
        if isinstance(entry, str) or _enabled(entry.when, targets, manifest)
    )
