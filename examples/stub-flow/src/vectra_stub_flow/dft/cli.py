"""Command line for the DFT team."""

from .._downstream_cli import downstream_app
from .stages import STAGES

app = downstream_app("Run DFT insertion, scan Tcl and vector simulation.", STAGES)
