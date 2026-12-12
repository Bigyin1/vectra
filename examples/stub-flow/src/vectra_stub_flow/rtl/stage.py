"""Publish the RTL package consumed by downstream stages."""

from __future__ import annotations

from vectra.api.records import Record

from .context import RtlContext


def publish(context: RtlContext) -> Record:
    """Publish the primary package from the prepared checkout."""
    return context.publish()
