"""Native Conan lifecycle of a working or editable recipe."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from ...api.errors import Conflict
from ..packages.history import ROOT, History, Pin, PinSources, PinStep
from ..packages.metadata import RecipeSpec
from ..packages.references import Ref
from .binary import BinaryRecipe

if TYPE_CHECKING:
    from ...api.recipes import Input
    from ..conan.commands import ConanCommands


@dataclass(frozen=True)
class SelectedPin:
    pin: Pin
    steps: PinSources

    @property
    def root(self) -> PinStep:
        return self.steps[ROOT]

    @property
    def source(self) -> str:
        return ", ".join(self.root.via)

    @classmethod
    def inherited(cls, pin: Pin, parent: str, history: History) -> SelectedPin:
        steps = history.pin_sources.get(pin.ref.package_name, {})
        renamed = {parent if key == ROOT else key: step for key, step in steps.items()}
        return cls(pin, {ROOT: PinStep(via=(parent,)), **renamed})

    def describe(self, owner: str) -> str:
        """Show each edge once, including both branches of a diamond."""
        edges = []
        for key, step in self.steps.items():
            label = owner if key == ROOT else key
            if step.declared:
                edges.append(f"{label} [declared here]")
            if step.via:
                edges.append(f"{label} via {', '.join(step.via)}")
        return " | ".join(edges)

    def merged(self, other: SelectedPin) -> SelectedPin:
        left, right = self.root, other.root
        root = PinStep(
            declared=left.declared or right.declared,
            via=tuple(sorted(set(left.via + right.via))),
        )
        return SelectedPin(self.pin, {**self.steps, **other.steps, ROOT: root})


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
    _inputs: ClassVar[Mapping[str, Input]] = {}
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
        consumer = self._conan_node.recipe == "Consumer"
        dev = consumer and self.conf.get("user.vectra:dev", default=False, check_type=bool)
        for item in self._inputs.values():
            active = item._active(root=consumer, dev=dev)
            if active or (consumer and item.pin):
                # A working consumer also needs the runtime closure of its build inputs.
                # Only the published recipe makes those edges private.
                scope = "runtime" if item.scope == "build" else item.scope
                self._require_input(item.ref, scope, item.options, inactive=not active)

    def _binary_inputs(self) -> set[str]:
        if not self._inputs:
            return {dep.ref.name for dep in self.dependencies.direct_host.values()}
        return {name for name, item in self._inputs.items() if item.scope != "dev"}

    def _check_pins(self, client: ConanCommands, *, refresh: bool) -> None:
        """Check the resolved choices before Conan writes a lock or starts a tool."""
        if self._conan_node.recipe != "Consumer" or not self._inputs:
            return
        pins = self._inherited_pins(client, refresh=refresh)
        selected = {name for name, item in self._inputs.items() if item.pin}
        # A visible runtime dependency can select a pinned package transitively.
        for package in self.dependencies.host.values():
            name = package.ref.name
            if name not in pins and name not in selected:
                continue
            if not package.ref.revision:
                self._check_editable_pin(Ref(str(package.ref)), pins.get(name))
                continue
            ref = Ref(package.ref.repr_notime())
            data = package.conan_data or {}
            interfaces = RecipeSpec.read(data["vectra"], ref).interfaces if "vectra" in data else {}
            pin = Pin(
                ref=ref,
                package_id=package.pref.package_id,
                interfaces=tuple(sorted(interfaces)),
            )
            if name in selected or pin != pins[name].pin:
                local = SelectedPin(pin, {ROOT: PinStep(declared=True)})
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

    def _inherited_pins(self, client: ConanCommands, *, refresh: bool) -> dict[str, SelectedPin]:
        from ..conan.metadata import documents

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
            if "vectra" not in (package.conan_data or {}):
                continue
            history = documents(client, package.pref.repr_notime(), refresh=refresh).history
            parent = f"{ref}:{package.pref.package_id}"
            for pin in history.pins:
                _add_pin(pins, SelectedPin.inherited(pin, parent, history), str(self.ref))
        return pins

    def layout(self) -> None:
        """Expose project sources through Conan's editable layout."""
        self.folders.source = "."
        self.cpp.source.srcdirs = ["."]
