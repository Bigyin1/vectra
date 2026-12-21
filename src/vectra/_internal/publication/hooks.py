"""Native Conan lifecycle of a working or editable recipe."""

from __future__ import annotations

from typing import cast

from conan.api.model import PkgReference  # type: ignore[import-untyped]

from ...api.errors import Conflict
from ..packages.references import Ref
from .binary import BinaryRecipe


def _add_pin(pins: dict[str, tuple[str, str]], key: str, source: str) -> None:
    name = key.partition("/")[0]
    expected, origin = pins.setdefault(name, (key, source))
    if expected != key:
        raise Conflict(
            f"Conflicting upstream pin for {name}: {origin} requires {expected}, "
            f"but {source} selects {key}"
        )


class ConanHooks(BinaryRecipe):
    _upstream_pins: tuple[str, ...] = ()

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
        consumer = self._conan_node.recipe == "Consumer"
        if consumer:
            active.add("build")
            if self.conf.get("user.vectra:dev", default=False, check_type=bool):
                active.add("dev")
        for item in self._inputs.values():
            if item.scope in active:
                self.requires(item.ref)
            elif consumer and item.pin:
                self._require_pin(item.ref)

    def validate(self) -> None:
        """Check the resolved choices before Conan writes a lock or starts a tool."""
        if self._conan_node.recipe != "Consumer" or not self._inputs:
            return
        pins = self._inherited_pins()
        selected = {name for name, item in self._inputs.items() if item.pin}
        # A visible runtime dependency can select a pinned package transitively.
        for package in self.dependencies.host.values():
            name = package.ref.name
            if name not in pins and name not in selected:
                continue
            if not package.ref.revision:
                if name in pins and pins[name][0].partition("#")[0] != str(package.ref):
                    _add_pin(pins, str(package.ref), str(self.ref))
                self.output.warning(f"Cannot verify the exact pin for editable {package.ref}")
                continue
            key = PkgReference(package.ref, package.pref.package_id).repr_notime()
            _add_pin(pins, key, str(self.ref))
        self._upstream_pins = tuple(sorted(key for key, _ in pins.values()))

    def _inherited_pins(self) -> dict[str, tuple[str, str]]:
        pins: dict[str, tuple[str, str]] = {}
        component = self._package_ref.component_name
        if component is None:
            return pins
        for package in self.dependencies.direct_host.values():
            item = self._inputs[package.ref.name]
            if item.scope != "build" or Ref(item.ref).component_name != component:
                continue
            if not package.ref.revision:
                self.output.warning(f"Editable upstream {package.ref} has no published pins")
                continue
            data = package.conan_data or {}
            for key in cast(list[str], data.get("upstream_pins", ())):
                _add_pin(pins, key, str(package.ref))
        return pins

    def layout(self) -> None:
        """Expose project sources through Conan's editable layout."""
        self.folders.source = "."
        self.cpp.source.srcdirs = ["."]
