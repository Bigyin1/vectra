"""SCM coordinates and recipe locations within a shared checkout."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ...api.errors import InvalidPackage


@dataclass(frozen=True)
class Repository:
    url: str
    commit: str
    recipe_dir: PurePosixPath

    @classmethod
    def from_scm(cls, scm: object) -> Repository:
        if not scm:
            raise InvalidPackage("The package has no repository source")
        if not isinstance(scm, Mapping):
            raise InvalidPackage("Invalid repository coordinates")
        url, commit = scm.get("url"), scm.get("commit")
        if not isinstance(url, str) or not url or not isinstance(commit, str) or not commit:
            raise InvalidPackage("Invalid repository coordinates")
        directory = scm.get("recipe_dir", ".")
        if not isinstance(directory, str) or "\\" in directory:
            raise InvalidPackage("Invalid recipe directory in repository source")
        recipe_dir = PurePosixPath(directory)
        if recipe_dir.is_absolute() or ".." in recipe_dir.parts:
            raise InvalidPackage("Recipe directory must stay inside the repository")
        return cls(url, commit, recipe_dir)

    @property
    def checkout_name(self) -> str:
        key = hashlib.sha256(f"{self.url}\n{self.commit}".encode()).hexdigest()[:16]
        return f"checkout-{key}"

    def recipe_directory(self, checkout: Path) -> Path:
        root = checkout.resolve()
        path = (root / self.recipe_dir).resolve()
        if not path.is_relative_to(root):
            raise InvalidPackage("Recipe directory must stay inside the repository")
        return path
