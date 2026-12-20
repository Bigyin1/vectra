"""Pin the direct inputs of a publication to the revisions selected by Conan."""

from ...api.errors import InvalidPackage
from ...api.records import Ref
from ..packages.graph import Graph


def pin_dependencies(graph: Graph, declared: tuple[Ref, ...]) -> tuple[Ref, ...]:
    if editable := next((item for item in graph.records if item.is_editable), None):
        raise InvalidPackage(f"Publication cannot use editable input {editable.ref}")
    pins = tuple(graph.resolve_ref(ref) for ref in declared)
    if set(pins) != {item.ref for item in graph.dependencies()}:
        raise InvalidPackage("A package must publish its declared dependencies")
    for ref in pins:
        if ref.revision is None:
            raise InvalidPackage(f"Publication input {ref} needs an exact published revision")
    return pins
