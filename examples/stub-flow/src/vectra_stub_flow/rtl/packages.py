"""Consumer-owned subset for physical lint."""

from vectra.api.runtime import Artifact, Interface

from ..components.packages import TimingModels


class Abstract(Interface):
    id = "vectra.physical.layout"
    version = "1.0"
    lef = Artifact()


class PhysicalModel(Interface):
    timing = TimingModels.bind()
    physical = Abstract.bind()
