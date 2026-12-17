"""Stage identifiers shared by recipes and result packages."""

from enum import Enum


class Stage(str, Enum):
    """Logical stages, independent of Conan names and artifact roles."""

    RTL = "rtl"
    DFT_RTL = "dft-rtl"
    SYNTH = "synth"
    SCAN_TCL = "scan-tcl"
    ROUTE = "route"
    DFT_SIM = "dft-sim"
