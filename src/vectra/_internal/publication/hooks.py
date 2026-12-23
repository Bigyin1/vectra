"""Native Conan lifecycle of a working or editable recipe."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar

from .binary import BinaryRecipe

if TYPE_CHECKING:
    from ...api.recipes import Input


INPUT_MODE = "full_mode"


class ConanHooks(BinaryRecipe):
    _inputs: ClassVar[Mapping[str, Input]] = {}

    def init(self) -> None:
        """Expose metadata and local paths for an editable Conan project."""
        record = self._publication_input()
        self.conan_data = {
            **(self.conan_data or {}),
            "vectra": record._metadata(),
            "files": {name: str(path) for name, path in record.files.items()},
        }

    def requirements(self) -> None:
        consumer = self._conan_node.recipe == "Consumer"
        dev = consumer and self.conf.get("user.vectra:dev", default=False, check_type=bool)
        for item in self._inputs.values():
            if item._active(root=consumer, dev=dev):
                # The working root consumes all its active inputs directly.
                self._require(
                    item.ref, build=item.scope == "build", options=item.options, mode=INPUT_MODE
                )

    def layout(self) -> None:
        """Expose project sources through Conan's editable layout."""
        self.folders.source = "."
        self.cpp.source.srcdirs = ["."]
