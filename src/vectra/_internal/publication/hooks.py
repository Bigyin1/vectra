"""Native Conan lifecycle of a working or editable recipe."""

from __future__ import annotations

from dataclasses import dataclass

from ...api.errors import Conflict
from ..packages.history import History, Pin, PinSources, PinStep
from ..packages.references import Ref
from .binary import BinaryRecipe


@dataclass(frozen=True)
class SelectedPin:
    pin: Pin
    steps: PinSources

    @property
    def source(self) -> str:
        return ", ".join(self.steps["."].via)

    @classmethod
    def inherited(cls, pin: Pin, parent: str, history: History) -> SelectedPin:
        steps = history.pin_sources.get(pin.ref.package_name, {})
        renamed = {parent if key == "." else key: step for key, step in steps.items()}
        return cls(pin, {".": PinStep(via=(parent,)), **renamed})

    def describe(self, owner: str) -> str:
        """Show each edge once, including both branches of a diamond."""
        edges = []
        for key, step in self.steps.items():
            label = owner if key == "." else key
            if step.declared:
                edges.append(f"{label} [declared here]")
            if step.via:
                edges.append(f"{label} via {', '.join(step.via)}")
        return " | ".join(edges)

    def merged(self, other: SelectedPin) -> SelectedPin:
        left, right = self.steps["."], other.steps["."]
        root = PinStep(
            declared=left.declared or right.declared,
            via=tuple(sorted(set(left.via + right.via))),
        )
        return SelectedPin(self.pin, {**self.steps, **other.steps, ".": root})


def _add_pin(pins: dict[str, SelectedPin], incoming: SelectedPin, owner: str) -> None:
    name = incoming.pin.ref.package_name
    previous = pins.get(name)
    if previous is None:
        pins[name] = incoming
    elif previous.pin != incoming.pin:
        raise Conflict(
            f"Conflicting upstream pin for {name}: {previous.describe(owner)} requires "
            f"{previous.pin}, but {incoming.describe(owner)} selects {incoming.pin}"
        )
    else:
        pins[name] = previous.merged(incoming)


class ConanHooks(BinaryRecipe):
    _pins: tuple[SelectedPin, ...] = ()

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
                self._check_editable_pin(Ref(str(package.ref)), pins.get(name))
                continue
            metadata = (package.conan_data or {}).get("vectra", {})
            pin = Pin(
                ref=Ref(package.ref.repr_notime()),
                package_id=package.pref.package_id,
                interfaces=tuple(sorted(metadata.get("interfaces", {}))),
                tags=metadata.get("tags", ()),
            )
            if name in selected or pin != pins[name].pin:
                local = SelectedPin(pin, {".": PinStep(declared=True)})
                _add_pin(pins, local, str(self.ref))
        self._pins = tuple(pins[name] for name in sorted(pins))

    def _check_editable_pin(self, ref: Ref, selection: SelectedPin | None) -> None:
        if selection and selection.pin.ref.without_revision() != ref:
            raise Conflict(
                f"Conflicting upstream pin for {ref.package_name}: "
                f"{selection.describe(str(self.ref))} requires {selection.pin}, "
                f"but {self.ref} selects {ref}"
            )
        self.output.warning(
            f"{self.ref}: editable {ref} has no published revision. "
            "Only its version can be checked against inherited pins."
        )

    def _inherited_pins(self) -> dict[str, SelectedPin]:
        pins: dict[str, SelectedPin] = {}
        for package in self.dependencies.direct_host.values():
            item = self._inputs[package.ref.name]
            if not item.inherit_pins:
                continue
            if not package.ref.revision:
                self.output.warning(
                    f"{self.ref}: cannot inherit pins from editable build input {package.ref}. "
                    "Use the published package to check the full chain."
                )
                continue
            ref = Ref(package.ref.repr_notime())
            history = History.read(package.conan_data or {}, ref)
            parent = f"{ref}:{package.pref.package_id}"
            for pin in history.pins:
                _add_pin(pins, SelectedPin.inherited(pin, parent, history), str(self.ref))
        return pins

    def layout(self) -> None:
        """Expose project sources through Conan's editable layout."""
        self.folders.source = "."
        self.cpp.source.srcdirs = ["."]
