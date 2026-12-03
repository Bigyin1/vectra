"""Build ordered RTL source lists from module declarations and Nix-resolved roots."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

import networkx as nx
from module_file import (
    ExternalImport,
    Module,
    ModuleError,
    _Name,
    _YamlModel,
    load_modules,
    source_defines,
    source_paths,
)
from pydantic import Field, model_validator


class Component(_YamlModel):
    """RTL root and direct dependencies supplied by the caller."""

    identity: _Name
    name: _Name
    kind: Literal["soft-ip", "hard-macro", "techlib", "compiled-memory"]
    root: Path
    top: _Name | None = None
    targets: list[_Name] = Field(default_factory=list)
    dependencies: dict[_Name, Component] = Field(default_factory=dict)

    @property
    def is_macro(self) -> bool:
        return self.kind in ("hard-macro", "compiled-memory")

    @model_validator(mode="after")
    def require_macro_top(self) -> Component:
        if self.is_macro and self.top is None:
            raise ModuleError(f"{self.name} requires a fixed RTL top")
        return self

    def select(
        self, top: str | None, targets: Iterable[str] | None, *, testbench: bool = False
    ) -> tuple[str | None, frozenset[str]]:
        name = self.top if top is None else top
        defaults = frozenset(self.targets)
        selected = defaults if targets is None else frozenset(targets)
        if self.is_macro and not testbench and (name, selected) != (self.top, defaults):
            raise ModuleError(f"{self.name} fixes RTL top {self.top!r} and targets {self.targets}")
        return name, selected

    def dependency(self, name: str) -> Component:
        matches = {
            dep.identity: dep
            for alias, dep in self.dependencies.items()
            if name in (alias, dep.name, dep.name.rsplit(".", 1)[-1])
        }
        if len(matches) != 1:
            raise ModuleError(f"Expected one direct RTL dependency {name!r} of {self.name}")
        return next(iter(matches.values()))


@dataclass(frozen=True)
class SourceList:
    """Source groups and options in dependency order."""

    pkg_src: tuple[Path, ...]
    rtl_src: tuple[Path, ...]
    model_src: tuple[Path, ...]
    incdirs: tuple[Path, ...]
    defines: tuple[str, ...]
    macros: tuple[str, ...]

    @property
    def files(self) -> tuple[Path, ...]:
        """All files in compilation order, starting with HDL packages."""
        return tuple(dict.fromkeys((*self.pkg_src, *self.rtl_src, *self.model_src)))


@dataclass(frozen=True)
class _SelectedModule:
    root: Path
    manifest: Path
    module: Module
    targets: frozenset[str]


class _SourceLists:
    def __init__(self, *, exclude_macros: bool) -> None:
        self.exclude_macros = exclude_macros
        self.macros: dict[str, None] = {}
        self.components: dict[str, dict[str, tuple[Path, Module]]] = {}
        self.graph: nx.DiGraph[tuple[str, str]] = nx.DiGraph()
        self.selected: dict[tuple[str, str], _SelectedModule] = {}

    def build(self, root: Component, name: str, targets: frozenset[str]) -> SourceList:
        self.graph.clear()
        self.selected.clear()
        self.macros.clear()
        self._visit(root, name, targets)
        modules = self._ordered_modules((root.identity, name))
        return SourceList(
            pkg_src=_paths(modules, "pkg_src"),
            rtl_src=_paths(modules, "rtl_src"),
            model_src=_paths(modules, "model_src"),
            incdirs=_paths(modules, "incdirs"),
            macros=tuple(self.macros),
            defines=tuple(
                dict.fromkeys(
                    value
                    for item in modules
                    for value in source_defines(item.module, item.manifest, item.targets)
                )
            ),
        )

    def _ordered_modules(self, root: tuple[str, str]) -> tuple[_SelectedModule, ...]:
        try:
            cycle = nx.find_cycle(self.graph, source=root)
        except nx.NetworkXNoCycle:
            order = nx.dfs_postorder_nodes(self.graph, source=root)
            return tuple(self.selected[key] for key in order)
        nodes = (cycle[0][0], *(target for _, target in cycle))
        chain = " -> ".join(f"{module} ({component})" for component, module in nodes)
        raise ModuleError(f"RTL module dependency cycle: {chain}")

    def modules(self, component: Component) -> dict[str, tuple[Path, Module]]:
        if component.identity not in self.components:
            self.components[component.identity] = load_modules(component.root.resolve())
        return self.components[component.identity]

    def _module(self, component: Component, name: str) -> tuple[Path, Module]:
        try:
            return self.modules(component)[name]
        except KeyError as error:
            raise ModuleError(f"Unknown RTL module {name!r} in {component.name}") from error

    def _visit(self, component: Component, name: str, targets: frozenset[str]) -> None:
        key = (component.identity, name)
        previous = self.selected.get(key)
        if previous is not None:
            if previous.targets != targets:
                raise ModuleError(
                    f"RTL module {name!r} in {component.name} was requested with different "
                    "targets: "
                    f"{sorted(previous.targets)} and {sorted(targets)}"
                )
            return
        self.graph.add_node(key)
        manifest, module = self._module(component, name)
        self.selected[key] = _SelectedModule(component.root.resolve(), manifest, module, targets)
        for dependency in module.deps.local:
            self.graph.add_edge(key, (component.identity, dependency))
            self._visit(component, dependency, targets)
        for external in module.deps.external:
            self._import(component, key, external)

    def _import(self, parent: Component, key: tuple[str, str], dependency: ExternalImport) -> None:
        component = parent.dependency(dependency.name)
        if component.is_macro:
            self.macros[component.identity] = None
        for name in dependency.imports:
            _, targets = component.select(name, dependency.targets)
            if component.is_macro and self.exclude_macros:
                continue
            if not self._module(component, name)[1].exported:
                raise ModuleError(f"RTL module {name!r} in {component.name} is not exported")
            self.graph.add_edge(key, (component.identity, name))
            self._visit(component, name, targets)


def _paths(modules: tuple[_SelectedModule, ...], group: str) -> tuple[Path, ...]:
    paths: dict[Path, None] = {}
    for item in modules:
        entries = getattr(item.module, group)
        paths.update(
            dict.fromkeys(
                source_paths(
                    entries, item.manifest, item.root, item.targets, directories=group == "incdirs"
                )
            )
        )
    return tuple(paths)


def source_list(
    rtl: Component,
    top: str | None = None,
    *,
    targets: Iterable[str] | None = None,
    exclude_macros: bool = False,
) -> SourceList:
    """Select an RTL module and its reachable sources."""
    name, selected = rtl.select(top, targets)
    if name is None:
        raise ModuleError(f"Select an RTL top module for {rtl.name}")
    return _SourceLists(exclude_macros=exclude_macros).build(rtl, name, selected)


def testbench_sources(
    rtl: Component,
    top: str | None = None,
    *,
    targets: Iterable[str] | None = None,
    exclude_macros: bool = False,
) -> dict[str, SourceList]:
    """Select one testbench or generate separate lists for every marked testbench."""
    resolver = _SourceLists(exclude_macros=exclude_macros)
    names = sorted(name for name, (_, module) in resolver.modules(rtl).items() if module.testbench)
    if top is not None:
        if top not in names:
            raise ModuleError(f"Unknown testbench {top!r} in {rtl.name}")
        names = [top]
    if not names:
        raise ModuleError(f"No testbench modules declared in {rtl.name}")
    _, selected = rtl.select(top, targets, testbench=True)
    return {name: resolver.build(rtl, name, selected) for name in names}


class _Selection(_YamlModel):
    rtl: Component
    top: str | None
    targets: list[str] | None
    exclude_macros: bool
    testbenches: bool


def _document(sources: SourceList) -> dict[str, object]:
    return asdict(sources) | {"files": sources.files}


def main(selection: Path, output: Path) -> None:
    """Write the selected source list as JSON for tool stages."""
    spec = _Selection.model_validate_json(selection.read_text(encoding="utf-8"))
    document: dict[str, object]
    if spec.testbenches:
        lists = testbench_sources(
            spec.rtl, spec.top, targets=spec.targets, exclude_macros=spec.exclude_macros
        )
        document = {name: _document(sources) for name, sources in lists.items()}
    else:
        sources = source_list(
            spec.rtl, spec.top, targets=spec.targets, exclude_macros=spec.exclude_macros
        )
        document = _document(sources)
    output.write_text(json.dumps(document, default=str) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
