"""Reusable commands and options for flows using vectra[cli]."""

from .common.context import recipe_command, rtl_command
from .common.options import ConfigOption, LogFileOption, LogLevelOption, RecipeOption, vectra_config
from .conan.lock import add_lock_command
from .conan.stages import add_stage_commands
from .conan.tree import add_tree_command
from .conan.workspace import create_workspace_app
from .rtl.completion import RtlTarget, RtlTop, rtl_top_argument
from .rtl.init import RtlInitContext, add_init_rtl_project_command
from .rtl.slang import add_slang_command

__all__ = [
    "ConfigOption",
    "LogFileOption",
    "LogLevelOption",
    "RecipeOption",
    "RtlInitContext",
    "RtlTarget",
    "RtlTop",
    "add_init_rtl_project_command",
    "add_lock_command",
    "add_slang_command",
    "add_stage_commands",
    "add_tree_command",
    "create_workspace_app",
    "recipe_command",
    "rtl_command",
    "rtl_top_argument",
    "vectra_config",
]
