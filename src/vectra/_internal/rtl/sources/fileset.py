"""Select File Set cases and expand their tool inputs."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from ...errors import InvalidPackage
from ..model import BuildContext
from .paths import SourcePaths, filtered_paths, source_candidates

Name = Annotated[str, StringConstraints(min_length=1)]
TopName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class FileSelection(BaseModel):
    """Files and search paths contributed by a File Set or a matched selector."""

    model_config = ConfigDict(extra="forbid", strict=True)

    files: list[Name] = Field(default_factory=list)
    exclude: list[Name] = Field(default_factory=list)
    incdirs: list[Name] | None = None
    vlibs: list[Name] = Field(default_factory=list)


def expand_files(value: object) -> object:
    """A list in a File Set or a selector case names its source files."""
    return {"files": value} if isinstance(value, list) else value


SelectorName = Annotated[str, StringConstraints(pattern=r"^(options|context)\.\S+$")]
Case = Annotated[
    FileSelection,
    BeforeValidator(expand_files, json_schema_input_type=FileSelection | list[Name]),
]
Cases = Annotated[dict[Name, Case], Field(min_length=1)]


class FileSet(FileSelection):
    """A named group of source files with optional configuration alternatives."""

    blackbox: bool = Field(
        default=False,
        description="Keep these files for the EDA tool and skip their contents during analysis.",
    )
    select: dict[SelectorName, Cases] = Field(
        default_factory=dict,
        description="Select cases by options.<name> or context.<name>, in declaration order.",
        json_schema_extra={"additionalProperties": False},
    )

    def selected(
        self,
        options: Mapping[str, str],
        context: BuildContext,
        description: str,
    ) -> tuple[FileSelection, ...]:
        matching = []
        for selector, cases in self.select.items():
            source, _, field = selector.partition(".")
            if source == "options":
                kind = "Conan option"
                value = options.get(field)
            else:
                kind = "build context"
                value = context.get(field, "default" if "default" in cases else None)
            if value is None:
                raise InvalidPackage(f"{description}: {kind} {field!r} is missing")
            if value not in cases:
                raise InvalidPackage(f"{description}: {kind} {field!r} has no case for {value!r}")
            logging.getLogger(__name__).debug(
                "Selected case for %s: %s %s=%r", description, kind, field, value
            )
            matching.append(cases[value])
        return tuple(matching)


@dataclass(frozen=True)
class FileInputs:
    """Expanded paths contributed by one File Set."""

    files: tuple[Path, ...]
    incdirs: tuple[Path, ...]
    vlibs: tuple[Path, ...]
    name: str
    excluded_files: tuple[Path, ...] = ()
    blackbox: bool = False


def resolve_fileset(
    paths: SourcePaths,
    definition: FileSet,
    cases: tuple[FileSelection, ...],
    *,
    name: str = "rtl",
) -> FileInputs:
    """Expand declared sources and apply exclusions in declaration order."""
    selected = (definition, *cases)
    sources = (entry for item in selected for entry in item.files)
    excluded = paths.exclusions(entry for item in selected for entry in item.exclude)
    omitted: dict[Path, None] | None = None if definition.blackbox else {}
    candidates = source_candidates(
        paths, paths.matches(sources, name=name), prune=excluded if definition.blackbox else None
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
        name,
        tuple(omitted or ()),
        blackbox=definition.blackbox,
    )


def _include_dirs(paths: SourcePaths, entries: Iterable[str]) -> tuple[Path, ...]:
    directories = tuple(dict.fromkeys(paths.resolve(entries, glob_filter=Path.is_dir)))
    if any(not path.is_dir() for path in directories):
        raise InvalidPackage(f"Include paths must be directories in {paths.root}")
    return directories
