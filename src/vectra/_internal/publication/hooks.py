"""Native Conan lifecycle of a working or editable recipe."""

from __future__ import annotations

from .binary import BinaryRecipe


class ConanHooks(BinaryRecipe):
    def init(self) -> None:
        """Expose metadata and local paths for an editable Conan project."""
        record = self._publication_input()
        self.conan_data = {
            **(self.conan_data or {}),
            "vectra": record._metadata(),
            "files": {name: str(path) for name, path in record.files.items()},
        }

    def requirements(self) -> None:
        active = {"runtime"}
        if self._conan_node.recipe == "Consumer":
            active.add("build")
            if self.conf.get("user.vectra:dev", default=False, check_type=bool):
                active.add("dev")
        for item in self._inputs.values():
            if item.scope in active:
                self.requires(item.ref)
            elif item.propagate:
                self._require_pin(item.ref)

    def layout(self) -> None:
        """Expose project sources through Conan's editable layout."""
        self.folders.source = "."
        self.cpp.source.srcdirs = ["."]
