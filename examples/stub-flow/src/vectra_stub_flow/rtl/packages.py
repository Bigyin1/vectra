"""Consumer-owned subset for physical lint."""

from vectra_physical import TimingModels

from vectra.api.runtime import Artifact, Interface, Package


class Abstract(Interface):
    id = "vectra.physical.layout"
    version = "1.0"
    lef = Artifact()


class PhysicalModel(Package):
    requires_interfaces = (
        TimingModels,
        Abstract,
    )

    @property
    def physical(self) -> Abstract:
        return self.interface(Abstract)

    @property
    def timing(self) -> TimingModels:
        return self.interface(TimingModels)
