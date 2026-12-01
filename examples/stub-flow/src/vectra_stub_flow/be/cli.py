"""Command line for the backend team."""

from .._cli import downstream_app
from .stages import STAGES

app = downstream_app("Run synthesis and physical implementation.", STAGES)
