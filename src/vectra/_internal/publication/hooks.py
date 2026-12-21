"""Native Conan lifecycle of a working or editable recipe."""

from __future__ import annotations

from dataclasses import dataclass

from ...api.errors import Conflict
from ..packages.history import History, Pin
from ..packages.references import Ref
from .binary import BinaryRecipe


@dataclass(frozen=True)
class SelectedPin:
    pin: Pin
    source: str


def _add_pin(pins: dict[str, SelectedPin], pin: Pin, source: str) -> None:
    name = pin.ref.package_name
    previous = pins.setdefault(name, SelectedPin(pin, source))
    if previous.pin != pin:
        raise Conflict(
            f"Conflicting upstream pin for {name}: {previous.source} requires {previous.pin}, "
            f"but {source} selects {pin}"
        )


class ConanHooks(BinaryRecipe):
    _pins: tuple[Pin, ...] = ()
    _inherited: tuple[SelectedPin, ...] = ()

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
                if name in pins and pins[name].pin.ref.without_revision() != Ref(str(package.ref)):
                    raise Conflict(
                        f"Conflicting upstream pin for {name}: {pins[name].source} requires "
                        f"{pins[name].pin}, but {self.ref} selects {package.ref}"
                    )
                self.output.warning(
                    f"{self.ref}: editable {package.ref} has no published revision. "
                    "Only its version can be checked against inherited pins."
                )
                continue
            metadata = (package.conan_data or {}).get("vectra", {})
            pin = Pin(
                ref=Ref(package.ref.repr_notime()),
                package_id=package.pref.package_id,
                schema_id=metadata.get("schema_id"),
            )
            _add_pin(pins, pin, str(self.ref))
        self._pins = tuple(pins[name].pin for name in sorted(pins))

    def _inherited_pins(self) -> dict[str, SelectedPin]:
        pins: dict[str, SelectedPin] = {}
        component = self.package_ref.component_name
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
            history = History.read(package.conan_data or {}, Ref(package.ref.repr_notime()))
            for pin in history.pins:
                _add_pin(pins, pin, str(package.ref))
        return pins

    def layout(self) -> None:
        """Expose project sources through Conan's editable layout."""
        self.folders.source = "."
        self.cpp.source.srcdirs = ["."]
