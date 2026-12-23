"""SCM coordinates and recipe locations within a shared checkout."""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ...api.errors import InvalidPackage


class Repository(BaseModel):
    model_config = ConfigDict(frozen=True)
    url: str = Field(min_length=1, strict=True)
    commit: str = Field(min_length=1, strict=True)
    recipe_dir: PurePosixPath = PurePosixPath(".")

    @classmethod
    def from_scm(cls, scm: object) -> Repository:
        if not scm:
            raise InvalidPackage("The package has no repository source")
        try:
            repository = cls.model_validate(scm)
        except ValidationError as error:
            raise InvalidPackage("Invalid repository coordinates") from error
        directory = repository.recipe_dir
        if directory.is_absolute() or ".." in directory.parts or "\\" in str(directory):
            raise InvalidPackage("Recipe directory must stay inside the repository")
        return repository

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
