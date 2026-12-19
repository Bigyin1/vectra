"""Conan recipe bases for projects that declare their Vectra manifest in Python."""

from .component import ComponentRecipe
from .package import PackageRecipe
from .stage import StageRecipe

__all__ = ["ComponentRecipe", "PackageRecipe", "StageRecipe"]
