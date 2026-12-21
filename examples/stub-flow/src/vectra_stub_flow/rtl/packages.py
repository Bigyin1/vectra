"""Consumer-owned subset for physical lint."""

from vectra_physical import TimingModels

from vectra.api.runtime import Artifact, Interface, Package


class Abstract(Interface):
    id = "vectra.physical.layout"
    version = "1.0"
    lef = Artifact()


class PhysicalModel(Package):
    timing = TimingModels.bind()
    physical = Abstract.bind()
