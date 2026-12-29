"""Run a recipe target or replay its prepared simulation projects."""

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ...errors import InvalidPackage
from ...packages.catalog import Catalog
from ..inputs import source_list
from ..sources.manifest import TARGET_PATTERN
from .edam import SimulationMode
from .simulation import Simulator, run_prepared, run_simulation


@dataclass(frozen=True, kw_only=True)
class SimulationRequest:
    """One invocation across the selected tops, independent of the CLI."""

    recipe: Path
    tool: Simulator
    build_only: bool = False
    target: str | None = "sim"
    top: str | None = None
    flags: Mapping[str, str] = field(default_factory=dict)
    dev: bool = True
    setup_only: bool = False
    run_only: bool = False
    build_options: tuple[str, ...] = ()
    run_options: tuple[str, ...] = ()

    @property
    def mode(self) -> SimulationMode:
        if self.build_only:
            return SimulationMode.ELAB
        return SimulationMode.GUI if "-gui" in self.run_options else SimulationMode.SIM

    @property
    def _runtime(self) -> tuple[str, ...]:
        # The GUI Make target already supplies -gui, including for standalone Make.
        return tuple(arg for arg in self.run_options if arg != "-gui")

    def execute(self, catalog_factory: Callable[[], Catalog] = Catalog) -> Iterator[Path]:
        """Yield completed project folders. Replay needs no recipe or Conan instance."""
        if self.build_only and "-gui" in self.run_options:
            raise InvalidPackage("--build-only cannot launch a GUI")
        if self.mode not in self.tool.modes:
            raise InvalidPackage(f"{self.tool.label} does not support {self.mode.value}")
        if not self.target or not re.fullmatch(TARGET_PATTERN, self.target):
            raise InvalidPackage(f"Invalid RTL target {self.target!r}")
        root = self.recipe.resolve().parent / ".vectra" / self.tool.key / self.target
        if self.run_only:
            yield from self._replay(root)
            return
        yield from self._prepare(root, catalog_factory())

    def _prepare(self, root: Path, catalog: Catalog) -> Iterator[Path]:
        project = catalog.read_recipe(self.recipe)
        if "rtl" not in project.pkg_types:
            raise InvalidPackage("Simulation requires an RTL project")
        data = source_list(
            catalog,
            project,
            self.top,
            target=self.target,
            flags={**self.flags, "tool": self.tool.key, "eda_vendor": self.tool.vendor},
            dev=self.dev,
        )
        tops = _checked_tops(data.tops)
        root.mkdir(parents=True, exist_ok=True)
        (root / "tops.txt").write_text("\n".join(tops) + "\n", encoding="utf-8")
        for name in tops:
            folder = root / name
            folder.mkdir(exist_ok=True)
            run_simulation(
                data,
                name,
                folder,
                tool=self.tool,
                mode=self.mode,
                setup_only=self.setup_only,
                build_options=self.build_options,
                run_options=self._runtime,
            )
            yield folder

    def _replay(self, root: Path) -> Iterator[Path]:
        if self.setup_only or self.flags or self.build_options or self.mode is SimulationMode.ELAB:
            raise InvalidPackage(
                "--run-only cannot be combined with --build-only, --setup-only, --flag "
                f"or --{self.tool.option_name}"
            )
        if self.top is None:
            path = root / "tops.txt"
            if not path.is_file():
                raise InvalidPackage(
                    f"No prepared tops in {root}. Pass TOP or run without --run-only first."
                )
            names = tuple(path.read_text(encoding="utf-8").splitlines())
        else:
            names = (self.top,)
        folders = [root / name for name in _checked_tops(names)]
        yield from run_prepared(folders, self.tool, self.mode, self._runtime)


def _checked_tops(tops: tuple[str, ...]) -> tuple[str, ...]:
    if not tops:
        raise InvalidPackage("Pass TOP or list tops in sources.yaml")
    for name in tops:
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", name):
            raise InvalidPackage(f"Expected a simple module name, got {name!r}")
    return tuple(dict.fromkeys(tops))
