"""Materialize a standalone RTL corpus project or resolve its raw single-unit inputs."""

from __future__ import annotations

from argparse import ArgumentParser
from collections.abc import Iterator, Sequence
from itertools import product
from pathlib import Path
from shutil import copytree, ignore_patterns
from string import Formatter

import yaml  # type: ignore[import-untyped]
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from tests.helpers import MANUAL_ORDER, locked_recipe, write_rtl_recipe
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.rtl.inputs import source_list
from vectra._internal.rtl.model import SourceList
from vectra.testing.configuration import configured_home

_PROJECTS = Path(__file__).parent / "single_unit"


def _coordinates(
    pattern: str, values: dict[str, Sequence[int | str]]
) -> Iterator[dict[str, int | str]]:
    # A name may appear in both a directory and its filename, as in models/{bank}/unused_{bank}.
    fields = dict.fromkeys(name for _, name, _, _ in Formatter().parse(pattern) if name)
    for indices in product(*(values[name] for name in fields)):
        yield dict(zip(fields, indices, strict=True))


def _render(templates: Path, root: Path, size: int | None) -> None:
    design = yaml.safe_load((templates / "design.yaml").read_text(encoding="utf-8"))
    axes: dict[str, int | list[str]] = design["axes"]
    if size is not None:
        if "index" not in axes or size < 1:
            raise ValueError("A positive size requires a scalable design with an index axis")
        axes["index"] = size
    values: dict[str, Sequence[int | str]] = {
        key: range(axis) if isinstance(axis, int) else axis for key, axis in axes.items()
    }
    counts = {key: len(axis) for key, axis in values.items()}
    env = Environment(
        loader=FileSystemLoader(templates),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,  # noqa: S701 - Emit literal HDL operators.
    )
    for pattern, filename in design["files"].items():
        template = env.get_template(filename)
        for indices in _coordinates(pattern, values):
            path = root / pattern.format(**indices)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as stream:
                stream.write(template.render(counts=counts, stem=path.stem, **indices))


def materialize(name: str, root: Path, *, size: int | None = None) -> Path:
    """Copy the static design and expand repeated HDL units into a new directory."""
    project = _PROJECTS / name
    if project.parent != _PROJECTS or not (project / "sources.yaml").is_file():
        raise ValueError(f"Unknown corpus design {name!r}")
    templates = project / "templates"
    if size is not None and not templates.is_dir():
        raise ValueError(f"Design {name!r} has no size parameter")
    copytree(project, root, ignore=ignore_patterns("templates"))
    if templates.is_dir():
        _render(templates, root, size)
    return write_rtl_recipe(root, Ref(f"fixture.{name}/1.0"))


def resolve(
    tmp_path: Path, name: str, target: str = "synth", *, size: int | None = None
) -> SourceList:
    """Prepare a fresh project and resolve its inputs before any timing starts."""
    path = materialize(name, tmp_path / name, size=size)
    catalog = Catalog(configured_home(tmp_path / "conan"))
    return source_list(catalog, locked_recipe(catalog, path), target=target, config=MANUAL_ORDER)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("design", choices=sorted(p.name for p in _PROJECTS.iterdir() if p.is_dir()))
    parser.add_argument("destination", type=Path)
    parser.add_argument("--size", type=int)
    args = parser.parse_args()
    materialize(args.design, args.destination, size=args.size)
