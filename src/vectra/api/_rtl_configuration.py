"""Inputs that select the RTL representation of a Conan graph."""

from dataclasses import dataclass
from enum import Enum

from .errors import InvalidPackage


class RtlTarget(str, Enum):
    """Standard RTL target names and their dependency selection conventions."""

    DEFAULT = "default"
    LINT = "lint"
    SYNTH = "synth"
    FPGA = "fpga"
    SIM = "sim"
    VERIF = "verif"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class BuildContext:
    """EDA tool environment shared by all components of one source list."""

    eda_vendor: str | None = None

    def __post_init__(self) -> None:
        if self.eda_vendor is not None and not self.eda_vendor.strip():
            raise InvalidPackage("EDA vendor must be a non-empty name")
