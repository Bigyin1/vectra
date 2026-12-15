"""Conan recipe bases for projects that declare their Vectra manifest in Python."""

from .package import PackageRecipe
from .rtl import RtlRecipe

__all__ = ["PackageRecipe", "RtlRecipe"]
