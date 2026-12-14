"""Select File Set cases and expand their tool inputs."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing_extensions import Self

from ....api._rtl_configuration import BuildContext
from ....api.errors import InvalidPackage
from .paths import SourcePaths, available_matches, filtered_paths, source_candidates

Name = Annotated[str, StringConstraints(min_length=1)]
TopName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class FileSelection(BaseModel):
    """Files and search paths contributed by a File Set or a matched selector."""

    model_config = ConfigDict(extra="forbid", strict=True)

    add: list[Name] = Field(default_factory=list)
    exclude: list[Name] = Field(default_factory=list)
    incdirs: list[Name] | None = None
    vlibs: list[Name] = Field(default_factory=list)


class SelectorCases(BaseModel):
    """Map resolved parameter values to File Set changes."""

    model_config = ConfigDict(extra="forbid", strict=True)

    cases: dict[Name, FileSelection] = Field(min_length=1)


class ConanOptionSelector(SelectorCases):
    """Select a case using the current package's Conan option."""

    conan_option: Name


class ContextSelector(SelectorCases):
    """Select a case using the flow's build context.

    The default case applies when the flow omits this option.
    """

    context: Name


Selector = ConanOptionSelector | ContextSelector


def _selector_key(selector: Selector) -> tuple[str, str]:
    if isinstance(selector, ConanOptionSelector):
        return "Conan option", selector.conan_option
    return "build context", selector.context


class FileSet(FileSelection):
    """A named group of source files with optional configuration alternatives."""

    encrypted: bool = Field(
        default=False, description="Pass these sources and Verilog libraries only to the EDA tool."
    )
    blackbox: bool = Field(
        default=False, description="Skip leaf models in PySlang and keep them for the EDA tool."
    )
    modules: list[TopName] = Field(
        default_factory=list,
        description="Case-sensitive module names or globs for encrypted or blackbox models.",
    )
    select: list[Selector] = Field(default_factory=list)
    discover_tops: bool | None = Field(
        default=None,
        description="Discover testbench tops by filename. Enabled by default for testbench.",
    )

    @property
    def skip_pyslang(self) -> bool:
        return self.encrypted or self.blackbox

    def all_selections(self) -> Iterable[FileSelection]:
        """Include inactive cases when binding paths and protecting vendor models."""
        yield self
        for selector in self.select:
            yield from selector.cases.values()

    @model_validator(mode="after")
    def _check_select(self) -> Self:
        if self.encrypted and self.blackbox:
            raise ValueError("Choose either encrypted: true or blackbox: true for a File Set")
        if self.modules and not self.skip_pyslang:
            raise ValueError("modules requires encrypted: true or blackbox: true")
        seen: set[tuple[str, str]] = set()
        for selector in self.select:
            kind, field = _selector_key(selector)
            if (kind, field) in seen:
                raise ValueError(
                    f"Duplicate select group for {kind} {field!r}. "
                    "Put all its cases in one select group in this File Set."
                )
            seen.add((kind, field))
        return self

    def selected(
        self,
        options: Mapping[str, str],
        context: BuildContext,
        description: str,
        *,
        required: bool = True,
    ) -> tuple[FileSelection, ...]:
        matching = []
        for selector in self.select:
            kind, field = _selector_key(selector)
            if isinstance(selector, ConanOptionSelector):
                value = options.get(field)
            else:
                default = "default" if "default" in selector.cases else None
                value = context.get(field, default)
            if not required and (value is None or value not in selector.cases):
                continue
            if value is None:
                raise InvalidPackage(f"{description}: {kind} {field!r} is missing")
            if value not in selector.cases:
                raise InvalidPackage(f"{description}: {kind} {field!r} has no case for {value!r}")
            logging.getLogger(__name__).debug(
                "Selected case for %s: %s %s=%r", description, kind, field, value
            )
            matching.append(selector.cases[value])
        return tuple(matching)


@dataclass(frozen=True)
class FileInputs:
    """Expanded paths contributed by one File Set."""

    files: tuple[Path, ...]
    incdirs: tuple[Path, ...]
    vlibs: tuple[Path, ...]
    add: tuple[str, ...]
    excluded_files: tuple[Path, ...] = ()
    encrypted: bool = False
    blackbox: bool = False
    modules: tuple[str, ...] = ()


def resolve_fileset(
    paths: SourcePaths,
    definition: FileSet,
    cases: tuple[FileSelection, ...],
    *,
    name: str = "rtl",
) -> FileInputs:
    """Expand declared additions and apply exclusions in declaration order."""
    selected = (definition, *cases)
    add = tuple(entry for item in selected for entry in item.add)
    excluded = paths.exclusions(entry for item in selected for entry in item.exclude)
    omitted: dict[Path, None] | None = None if definition.skip_pyslang else {}
    candidates = source_candidates(
        paths, paths.matches(add, name=name), prune=excluded if definition.skip_pyslang else None
    )
    files = tuple(dict.fromkeys(filtered_paths(paths, candidates, excluded, omitted)))
    incdirs = _include_dirs(paths, (path for item in selected for path in item.incdirs or ()))
    entries = paths.matches(entry for item in selected for entry in item.vlibs)
    libraries = tuple(dict.fromkeys(filtered_paths(paths, entries, excluded, omitted)))
    if any(not (path.is_dir() or path.is_file()) for path in libraries):
        raise InvalidPackage(f"Verilog libraries must be files or directories in {paths.root}")
    return FileInputs(
        files,
        incdirs,
        libraries,
        add,
        tuple(omitted or ()),
        encrypted=definition.encrypted,
        blackbox=definition.blackbox,
        modules=tuple(definition.modules) if files or libraries else (),
    )


def unselected_inputs(
    paths: SourcePaths, definition: FileSet, cases: tuple[FileSelection, ...]
) -> tuple[Path, ...]:
    """Collect declarations that may explain intentionally missing modules."""
    if definition.skip_pyslang:
        return ()
    selected = (definition, *cases)
    excluded = paths.exclusions(
        (entry for item in selected for entry in item.exclude), optional=True
    )
    entries = (entry for item in selected for entry in (*item.add, *item.vlibs))
    candidates = source_candidates(paths, available_matches(paths, entries), prune=excluded)
    return tuple(filtered_paths(paths, candidates, excluded, None, optional=True))


def _include_dirs(paths: SourcePaths, entries: Iterable[str]) -> tuple[Path, ...]:
    directories = tuple(dict.fromkeys(paths.resolve(entries, glob_filter=Path.is_dir)))
    if any(not path.is_dir() for path in directories):
        raise InvalidPackage(f"Include paths must be directories in {paths.root}")
    return directories
