"""Inputs that select the RTL representation of a Conan graph."""

from dataclasses import dataclass
from enum import Enum

from .errors import InvalidPackage


class RtlTarget(str, Enum):
    """Supported ways to consume an RTL component."""

    SYNTHESIS = "synthesis"
    FPGA = "fpga"
    SIM = "sim"
    VERIFY = "verify"


@dataclass(frozen=True)
class BuildContext:
    """EDA tool environment shared by all components of one source list."""

    eda_vendor: str | None = None

    def __post_init__(self) -> None:
        if self.eda_vendor is not None and not self.eda_vendor.strip():
            raise InvalidPackage("EDA vendor must be a non-empty name")


def parse_rtl_target(value: RtlTarget | str) -> RtlTarget:
    try:
        return RtlTarget(value)
    except ValueError as error:
        choices = ", ".join(member.value for member in RtlTarget)
        raise InvalidPackage(f"Unknown RTL target {value!r}. Choose one of {choices}") from error
