"""Adapt a DFT insertion result to the RTL source resolver."""

from vectra_rtl import BuildContext, RtlInputs, RtlProvider

from . import DftRtl


class DftRtlProvider(RtlProvider[DftRtl]):
    """Use the transformed RTL artifact without a source checkout."""

    interface = DftRtl

    def sources(self, model: DftRtl, *, target: str, context: BuildContext) -> RtlInputs:  # noqa: ARG002
        return RtlInputs(files=(model.rtl,))
