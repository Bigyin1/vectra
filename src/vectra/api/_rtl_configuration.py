"""Inputs that select the RTL representation of a Conan graph."""

from collections.abc import Mapping
from enum import Enum

from frozendict import frozendict
from typing_extensions import Self

from .errors import InvalidPackage

DEFAULT_TIMESCALE = "1ns/1ps"


class Ordering(str, Enum):
    """Ordering constraints to apply before checking a compilation unit."""

    NONE = "none"
    PACKAGES = "packages"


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


class BuildContext(frozendict[str, str]):
    """Flow-defined options shared by all components of one RTL source list.

    Pass option names and string values as a mapping or keyword arguments.
    Keyword arguments override entries from the mapping. The options select
    ``context`` cases in source manifests and leave Conan package IDs unchanged.
    """

    def __new__(cls, values: Mapping[str, str] | None = None, /, **options: str) -> Self:
        resolved = {**(values or {}), **options}
        for name, value in resolved.items():
            if (
                not isinstance(name, str)
                or not name.strip()
                or not isinstance(value, str)
                or not value.strip()
            ):
                raise InvalidPackage(
                    f"Build context option {name!r} needs a non-empty name and value"
                )
        # String enums keep their underlying value in reports and selector lookups.
        plain = {str.__str__(name): str.__str__(value) for name, value in resolved.items()}
        return super().__new__(cls, plain)
