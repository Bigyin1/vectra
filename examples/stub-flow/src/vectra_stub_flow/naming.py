"""Stub Flow conventions for names and component-local inputs."""

from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref


def component_name(ref: Ref | str) -> str | None:
    """Interpret the stub flow's component--stage convention."""
    package = ref.package_name if isinstance(ref, Ref) else ref
    name, separator, stage = package.partition("--")
    if separator and (not stage or stage.startswith("-") or "--" in stage):
        raise InvalidPackage(f"Expected component--stage, got {package!r}")
    return name if separator else None


def stage_ref(component: str, stage: str, version: str) -> Ref:
    ref = Ref(f"{component}--{stage}/{version}")
    if component_name(ref) != component:
        raise InvalidPackage(f"Invalid component {component!r}")
    return ref


def inherits_pins(owner: str | None, ref: str) -> bool:
    """Only inherit pins between explicitly named stages of the same component."""
    return owner is not None and component_name(Ref(ref)) == owner
