"""Read and write Conan locks and enforce release constraints."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from conan.api.model import RecipeReference  # type: ignore[import-untyped]
from conan.api.subapi.lockfile import LockfileAPI  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]

from ..errors import InvalidPackage
from ..log_sections import error_detail
from .graph import test_requirement_args
from .output import conan_output
from .types import NativeAPI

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


def create_lockfile(client: ConanCommands, recipe: Path, *, update: bool = False) -> Path:
    """Resolve the recipe afresh and write its native lockfile alongside it."""
    output = recipe.with_name("conan.lock")
    client.run(
        "lock",
        "create",
        str(recipe),
        *test_requirement_args(dev=True),
        "--lockfile=",
        "--lockfile-out",
        str(output),
        *(("--update",) if update else ()),
        *client.source_args,
    )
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


def check_lock_editables(conan: NativeAPI) -> None:
    editables = {*conan.local.editable_list(), *(conan.workspace.packages() or ())}
    if editables:
        names = ", ".join(sorted(ref.repr_notime() for ref in editables))
        raise InvalidPackage(
            f"Cannot create a release lockfile while Conan editable packages are active: {names}. "
            "Use the existing lockfile or run 'lock' without active editable packages."
        )
