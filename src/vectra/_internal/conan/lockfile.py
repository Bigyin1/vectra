"""Read and write Conan locks and enforce release constraints."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from conan.api.model import RecipeReference  # type: ignore[import-untyped]
from conan.api.subapi.lockfile import LockfileAPI  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]

from ...api.errors import CatalogError, InvalidPackage
from ..log_sections import error_detail
from .output import conan_output
from .types import NativeAPI, NativeGraph

if TYPE_CHECKING:
    from .commands import ConanCommands


def _unpinned_references(path: Path) -> set[str]:
    lockfile = LockfileAPI.get_lockfile(lockfile=str(path))
    contents = lockfile.serialize()
    unpinned = set()
    for group in ("requires", "build_requires", "python_requires", "config_requires"):
        for entry in contents.get(group, ()):
            reference = RecipeReference.loads(entry if isinstance(entry, str) else entry[0])
            if not reference.revision:
                unpinned.add(reference.repr_notime())
    return unpinned


def development_args(dev: bool) -> tuple[str, ...]:
    """Activate optional inputs only on the root consumer."""
    return ("--conf:host", "&:user.vectra:dev=True") if dev else ()


def create_lockfile(
    client: ConanCommands, recipe: Path, *, update: bool = False, dev: bool = False
) -> Path:
    """Resolve the recipe afresh and write its native lockfile alongside it."""
    from ..packages.recipe import StoredRecipe
    from .commands import command_graph
    from .graph import ResolvedConanGraph
    from .types import project_recipe

    output = recipe.with_name("conan.lock")
    extend = dev and output.exists() and not update
    with TemporaryDirectory(dir=output.parent) as temp:
        target = Path(temp) / "conan.lock"
        graph = command_graph(
            client.run(
                "graph",
                "info",
                str(recipe),
                *((f"--lockfile={output}", "--lockfile-partial") if extend else ("--lockfile=",)),
                *development_args(dev),
                "--lockfile-out",
                str(target),
                *(("--update",) if update else ()),
                *client.source_args,
            )
        )
        resolved = ResolvedConanGraph(graph)
        if update:
            available = (node for node in resolved.nodes.values() if node.binary != "Missing")
            for node in available:
                StoredRecipe.selected(client, node, refresh=True)
        if project := project_recipe(graph.root.conanfile):
            project._check_pins(client, refresh=False)
        target.replace(output)
    return output


def validate_release_lockfile(path: Path) -> None:
    """Reject dependency entries without a concrete recipe revision."""
    try:
        with conan_output():
            unpinned = _unpinned_references(path)
    except (ConanException, OSError) as error:
        raise InvalidPackage(f"Invalid release lockfile {path}: {error_detail(error)}") from error
    if unpinned:
        refs = ", ".join(sorted(unpinned))
        raise InvalidPackage(
            f"Release lockfile {path} has dependencies without recipe revisions: {refs}. "
            "Run 'lock' without active editable packages before publishing."
        )


def save_lockfile(graph: NativeGraph, output: Path) -> None:
    """Let Conan create an opaque lockfile from an already resolved graph."""
    try:
        with conan_output():
            lockfile = LockfileAPI.update_lockfile(None, graph, clean=True)
            LockfileAPI.save_lockfile(lockfile, str(output))
    except (ConanException, OSError) as error:
        raise CatalogError(
            f"Could not save dependency lockfile {output}: {error_detail(error)}"
        ) from error


def check_lock_editables(conan: NativeAPI) -> None:
    editables = {*conan.local.editable_list(), *(conan.workspace.packages() or ())}
    if editables:
        names = ", ".join(sorted(ref.repr_notime() for ref in editables))
        raise InvalidPackage(
            f"Cannot create a release lockfile while Conan editable packages are active: {names}. "
            "Use the existing lockfile or run 'lock' without active editable packages."
        )


@contextmanager
def install_lockfile(graph: NativeGraph, existing: Path | None) -> Iterator[Path]:
    """Reuse the project lock or pin a standalone lookup for this install only."""
    if existing is not None:
        yield existing
        return
    with TemporaryDirectory(prefix="vectra-lock-") as directory:
        path = Path(directory) / "conan.lock"
        save_lockfile(graph, path)
        yield path
