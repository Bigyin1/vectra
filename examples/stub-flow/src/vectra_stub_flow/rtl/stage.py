"""Publish the RTL package consumed by downstream stages."""

from __future__ import annotations

from vectra.api.records import Record

from .context import RtlContext


def publish(context: RtlContext) -> Record:
    """Validate the release top and publish its Git-backed RTL package."""
    metadata = context.metadata
    if metadata is not None and metadata.top is not None:
        context.sources()
    return context.publish()
