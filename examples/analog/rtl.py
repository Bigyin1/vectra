"""Consumer-side adapter. The vendor package never imports vectra-rtl."""

from vectra_rtl import BuildContext, RtlInputs, RtlProvider

from . import BehavioralModel


class AnalogModels(RtlProvider[BehavioralModel]):
    interface = BehavioralModel

    def sources(self, model: BehavioralModel, *, target: str, context: BuildContext) -> RtlInputs:  # noqa: ARG002
        return RtlInputs(files=(model.model,))
