"""Native Conan lifecycle of a working or editable recipe."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from conan.api.model import PkgReference  # type: ignore[import-untyped]

from ...api.errors import Conflict
from ..packages.references import Ref
from .binary import BinaryRecipe


@dataclass(frozen=True)
class Pin:
    key: str
    source: str
    schema_id: str | None

    @property
    def name(self) -> str:
        return self.key.partition("/")[0]


def _add_pin(pins: dict[str, Pin], pin: Pin) -> None:
    expected = pins.setdefault(pin.name, pin)
    if expected.key != pin.key:
        raise Conflict(
            f"Conflicting upstream pin for {pin.name}: {expected.source} requires {expected.key}, "
            f"but {pin.source} selects {pin.key}"
        )


class ConanHooks(BinaryRecipe):
    _pins: tuple[Pin, ...] = ()
    _inherited: tuple[Pin, ...] = ()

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
        self._inherited = tuple(pins.values())
        selected = {name for name, item in self._inputs.items() if item.pin}
        # A visible runtime dependency can select a pinned package transitively.
        for package in self.dependencies.host.values():
            name = package.ref.name
            if name not in pins and name not in selected:
                continue
            if not package.ref.revision:
                if name in pins and pins[name].key.partition("#")[0] != str(package.ref):
                    _add_pin(pins, Pin(str(package.ref), str(self.ref), None))
                self.output.warning(
                    f"{self.ref}: editable {package.ref} has no published revision. "
                    "Only its version can be checked against inherited pins."
                )
                continue
            key = PkgReference(package.ref, package.pref.package_id).repr_notime()
            metadata = (package.conan_data or {}).get("vectra", {})
            _add_pin(pins, Pin(key, str(self.ref), metadata.get("schema_id")))
        self._pins = tuple(pins[name] for name in sorted(pins))

    def _inherited_pins(self) -> dict[str, Pin]:
        pins: dict[str, Pin] = {}
        component = self._package_ref.component_name
        if component is None:
            return pins
        for package in self.dependencies.direct_host.values():
            item = self._inputs[package.ref.name]
            if item.scope != "build" or Ref(item.ref).component_name != component:
                continue
            if not package.ref.revision:
                self.output.warning(
                    f"{self.ref}: cannot inherit pins from editable build input {package.ref}. "
                    "Use the published package to check the full chain."
                )
                continue
            data = package.conan_data or {}
            schemas = cast(dict[str, str], data.get("pin_schemas", {}))
            for key in cast(list[str], data.get("upstream_pins", ())):
                _add_pin(pins, Pin(key, str(package.ref), schemas.get(key)))
        return pins

    def layout(self) -> None:
        """Expose project sources through Conan's editable layout."""
        self.folders.source = "."
        self.cpp.source.srcdirs = ["."]
