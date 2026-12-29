"""Select File Set cases and expand their tool inputs."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from ...errors import InvalidPackage
from .paths import SourcePaths, filtered_paths, source_candidates

Name = Annotated[str, StringConstraints(min_length=1)]
TopName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class FileAttributes(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    file_type: Annotated[str, StringConstraints(pattern=r"^\S+$")] | None = Field(
        default=None,
        description="EDAM file type. Accepted values depend on the tool.",
        examples=["verilogSource", "systemVerilogSource", "vhdlSource", "tclSource", "SDC", "xdc"],
    )
    is_include_file: bool = False
    include_path: Name | None = None


FileEntry = Name | Annotated[dict[Name, FileAttributes], Field(min_length=1, max_length=1)]


class FileSelection(BaseModel):
    """Files and search paths contributed by a File Set or a matched selector."""

    model_config = ConfigDict(extra="forbid", strict=True)

    files: list[FileEntry] = Field(default_factory=list)
    exclude: list[Name] = Field(default_factory=list)
    incdirs: list[Name] | None = None
    vlibs: list[Name] = Field(default_factory=list)


def expand_files(value: object) -> object:
    """A list in a File Set or a selector case names its source files."""
    return {"files": value} if isinstance(value, list) else value


RESERVED_FLAGS = ("target", "tool", "eda_vendor")
FLAG_PATTERN = r"[A-Za-z_][A-Za-z0-9_-]*"
FlagName = Annotated[str, StringConstraints(pattern=rf"^{FLAG_PATTERN}$")]
SelectorName = Annotated[str, StringConstraints(pattern=rf"^(options\.\S+|flags\.{FLAG_PATTERN})$")]
Case = Annotated[
    FileSelection,
    BeforeValidator(expand_files, json_schema_input_type=FileSelection | list[FileEntry]),
]
Cases = Annotated[dict[Name, Case], Field(min_length=1)]


class FileSet(FileSelection, FileAttributes):
    """A named group of source files with optional configuration alternatives."""

    blackbox: bool = Field(
        default=False,
        description="Keep these files for the EDA tool and skip their contents during analysis.",
    )
    select: dict[SelectorName, Cases] = Field(
        default_factory=dict,
        description="Select cases by Conan options or global flags in declaration order.",
        json_schema_extra={"additionalProperties": False},
    )

    def entries(self, cases: Iterable[FileSelection]) -> Iterable[tuple[str, FileAttributes]]:
        for selection in (self, *cases):
            for entry in selection.files:
                if isinstance(entry, str):
                    yield entry, self
                    continue
                ((path, attributes),) = entry.items()
                overrides = attributes.model_dump(exclude_unset=True)
                if overrides.get("is_include_file") is False:
                    overrides.setdefault("include_path", None)
                yield path, self.model_copy(update=overrides)


_T = TypeVar("_T")


def selected_cases(
    selectors: Mapping[str, Mapping[str, _T]],
    options: Mapping[str, str],
    flags: Mapping[str, str],
    description: str,
) -> tuple[_T, ...]:
    matching = []
    for selector, cases in selectors.items():
        source, _, key = selector.partition(".")
        if source == "options":
            kind = "Conan option"
            value = options.get(key)
        else:
            kind = "flag"
            value = flags.get(key)
            if value not in cases and "default" in cases:
                value = "default"
        if value is None:
            raise InvalidPackage(f"{description}: {kind} {key!r} is missing")
        if value not in cases:
            raise InvalidPackage(f"{description}: {kind} {key!r} has no case for {value!r}")
        logging.getLogger(__name__).debug(
            "Selected case for %s: %s %s=%r", description, kind, key, value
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
    file_types: dict[Path, str] = field(default_factory=dict)


def resolve_fileset(
    paths: SourcePaths,
    definition: FileSet,
    cases: tuple[FileSelection, ...],
    *,
    name: str = "rtl",
) -> FileInputs:
    """Expand declared sources and apply exclusions in declaration order."""
    selected = (definition, *cases)
    excluded = paths.exclusions(entry for item in selected for entry in item.exclude)
    omitted: dict[Path, None] | None = None if definition.blackbox else {}
    files: dict[Path, str | None] = {}
    headers: dict[Path, None] = {}
    for pattern, attributes in definition.entries(cases):
        candidates = source_candidates(
            paths,
            paths.matches([pattern], name=name),
            prune=excluded if definition.blackbox else None,
            headers=attributes.is_include_file,
            file_type=attributes.file_type,
        )
        matches = filtered_paths(paths, candidates, excluded, omitted)
        if attributes.is_include_file:
            headers.update(dict.fromkeys(_header_roots(paths, matches, attributes.include_path)))
        elif attributes.include_path is not None:
            raise InvalidPackage(
                f"include_path requires is_include_file in File Set {name!r}: {pattern}"
            )
        else:
            for path in matches:
                files.setdefault(path, attributes.file_type)
    incdirs = dict.fromkeys(
        _include_dirs(paths, (path for item in selected for path in item.incdirs or ()))
    )
    incdirs.update(headers)
    entries = paths.matches(entry for item in selected for entry in item.vlibs)
    libraries = tuple(dict.fromkeys(filtered_paths(paths, entries, excluded, omitted)))
    if any(not (path.is_dir() or path.is_file()) for path in libraries):
        raise InvalidPackage(f"Verilog libraries must be files or directories in {paths.root}")
    return FileInputs(
        tuple(files),
        tuple(incdirs),
        libraries,
        name,
        tuple(omitted or ()),
        blackbox=definition.blackbox,
        file_types={p: kind for p, kind in files.items() if kind},
    )


def _header_roots(paths: SourcePaths, headers: Iterable[Path], root: str | None) -> Iterable[Path]:
    if root is None:
        return (header.parent for header in headers)
    # Consume all matches to validate their boundaries before adding a search root.
    if not sum(1 for _ in headers):
        return ()
    return _include_dirs(paths, [root])


def _include_dirs(paths: SourcePaths, entries: Iterable[str]) -> tuple[Path, ...]:
    directories = tuple(dict.fromkeys(paths.resolve(entries, glob_filter=Path.is_dir)))
    if any(not path.is_dir() for path in directories):
        raise InvalidPackage(f"Include paths must be directories in {paths.root}")
    return directories
