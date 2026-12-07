"""Render the resolved RTL source list for inspection."""

from __future__ import annotations

from collections.abc import Mapping
from itertools import groupby
from pathlib import Path
from textwrap import indent
from typing import TYPE_CHECKING

import yaml  # type: ignore[import-untyped]

if TYPE_CHECKING:
    from ...api.records import JSON, Ref
    from ...api.rtl import SourceList
    from .inputs import SourceContribution
    from .manifest import SourcesManifest

_FILE_SECTIONS = {
    ".svh": "SystemVerilog headers (.svh)",
    ".vh": "Verilog headers (.vh)",
    ".sv": "SystemVerilog sources (.sv)",
    ".v": "Verilog sources (.v)",
}


def report_yaml(report: Mapping[str, JSON]) -> str:
    """Render a readable report with stable section order."""
    rendered: str = yaml.safe_dump(dict(report), sort_keys=False, allow_unicode=True)
    return rendered


def source_list_yaml(sources: SourceList, *, details: Mapping[str, JSON] | None = None) -> str:
    """Show file types in comments and keep the original compiler order."""
    options = report_yaml(
        {
            "tops": sources.tops,
            "single_unit": sources.single_unit,
            **_tool_options(sources),
        }
    )
    return options + _files_yaml(sources) + (report_yaml(details) if details else "")


def _files_yaml(sources: SourceList) -> str:
    if not sources.files:
        return "files: []\n"
    package_files = set(sources.package_files)
    blocks = ["files:\n"]
    for section, files in groupby(
        sources.files, key=lambda path: _file_section(path, package_files)
    ):
        items = yaml.safe_dump([str(path) for path in files], allow_unicode=True)
        blocks.extend((f"  # {section}\n", indent(items, "  ")))
    return "".join(blocks)


def _file_section(path: Path, package_files: set[Path]) -> str:
    if path in package_files:
        return "SystemVerilog package files"
    return _FILE_SECTIONS.get(path.suffix.lower(), "Other sources")


def source_targets(manifest: SourcesManifest, default: str | None) -> dict[str, JSON]:
    """List the root manifest's targets and the recipe's effective default."""
    targets: dict[str, JSON] = {
        name: {"tops": tuple(target.tops)} for name, target in manifest.targets.items()
    }
    if default is not None:
        targets.setdefault(default, {"tops": ()})
    return {"default_target": default, "top": manifest.top, "targets": targets}


def source_origins(contributions: Mapping[Ref, SourceContribution]) -> dict[str, JSON]:
    """Group the contributing inputs by their exact component reference."""
    return {str(ref): _origin_details(contribution) for ref, contribution in contributions.items()}


def _origin_storage(contribution: SourceContribution) -> tuple[str, Path | None]:
    record = contribution.record
    if record is None:
        return "project", contribution.root
    if record.is_editable:
        return "workspace", record.source
    if record.source is not None:
        return "git", record.source.resolve()
    if record._packaged_names:
        # Installed files append the artifact name to the package's artifacts directory.
        name = record._packaged_names[0]
        return "conan", record.files[name].parents[len(Path(name).parts) - 1].resolve()
    return "conan", None


def _origin_details(contribution: SourceContribution) -> dict[str, JSON]:
    sources, record = contribution.sources, contribution.record
    storage, root = _origin_storage(contribution)
    external = set(record._external_files.values()) if record else set()
    paths = dict.fromkeys((*sources.files, *sources.incdirs, *sources.vlibs))
    return {
        "storage": storage,
        "root": str(contribution.root),
        "files": tuple(map(str, sources.files)),
        **_tool_options(sources),
        "external_paths": tuple(
            str(path)
            for path in paths
            if path in external or root is None or not path.is_relative_to(root)
        ),
    }


def source_changes(before: SourceList, after: SourceList) -> dict[str, JSON]:
    """Report membership and relative order changes in the resolved inputs."""
    baseline = _ordered_inputs(before)
    changes: dict[str, JSON] = {
        name: _list_changes(baseline[name], values)
        for name, values in _ordered_inputs(after).items()
        if values != baseline[name]
    }
    if before.single_unit != after.single_unit:
        changes["single_unit"] = {"before": before.single_unit, "after": after.single_unit}
    return changes


def _ordered_inputs(sources: SourceList) -> dict[str, tuple[str, ...]]:
    return {
        "tops": sources.tops,
        **_tool_options(sources),
        "files": tuple(map(str, sources.files)),
        "package_files": tuple(map(str, sources.package_files)),
        "macros": tuple(map(str, sources.macros)),
    }


def _tool_options(sources: SourceList) -> dict[str, tuple[str, ...]]:
    return {
        "defines": sources.defines,
        "incdirs": tuple(map(str, sources.incdirs)),
        "vlibs": tuple(map(str, sources.vlibs)),
    }


def _list_changes(before: tuple[str, ...], after: tuple[str, ...]) -> dict[str, JSON]:
    before_set, after_set = set(before), set(after)
    common_before = tuple(value for value in before if value in after_set)
    common_after = tuple(value for value in after if value in before_set)
    changes: dict[str, JSON] = {
        "added": tuple(value for value in after if value not in before_set),
        "removed": tuple(value for value in before if value not in after_set),
    }
    if common_before != common_after:
        changes["order"] = {"before": common_before, "after": common_after}
    return changes
