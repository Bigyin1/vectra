"""Physical inputs consumed by RTL tools."""

from vectra.api.runtime import Artifact, Package


class PhysicalModel(Package):
    """The subset of a published layout required for physical lint."""

    schema_id = "stub.layout"
    schema_version = "2.0"
    liberty = Artifact()
    lef = Artifact()
