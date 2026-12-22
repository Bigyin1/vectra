"""Consumer-side adapter. The vendor package never imports vectra-rtl."""

from vectra_rtl import BuildContext, SourceList

from vectra.api.runtime import Package

from . import BehavioralModel


class AnalogModels:
    interface = BehavioralModel

    def sources(self, package: Package, *, target: str, context: BuildContext) -> SourceList:
        model = package.interface(BehavioralModel)
        return SourceList(files=(model.model,), target=target, context=context)
