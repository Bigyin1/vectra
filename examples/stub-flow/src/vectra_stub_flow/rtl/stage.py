"""Publish the RTL package consumed by downstream stages."""

from __future__ import annotations

from vectra.api.catalog import Catalog
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Record
from vectra.api.rtl import source_list


def publish(catalog: Catalog, project: RtlRecipe) -> Record:
    """Validate the release top and publish its Git-backed RTL package."""
    if project.rtl is not None and project.rtl.top is not None:
        source_list(catalog, project)
    return project.publish(catalog)
