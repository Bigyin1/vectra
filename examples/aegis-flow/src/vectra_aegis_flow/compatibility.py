"""Aegis rules for comparing the direct inputs of two stages."""

from collections.abc import Iterable

from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.runtime import Context, Package


def _selection(packages: Iterable[Package]) -> dict[tuple[Ref, str | None], Package]:
    return {(item.ref, item.package_id): item for item in packages}


def _describe(packages: Iterable[Package]) -> str:
    details = []
    for package in packages:
        options = ", ".join(
            f"{key}={value}" for key, value in sorted((package.options or {}).items())
        )
        identity = str(package.ref)
        if package.package_id:
            identity += f":{package.package_id}"
        details.append(f"{identity} ({options})" if options else identity)
    return ", ".join(details) or "none"


def require_same_inputs(ctx: Context, producer: Package, *contracts: type[Package]) -> None:
    """Compare complete direct selections by recipe revision and Conan package ID."""
    history = ctx.build_dependencies(producer)
    for contract in contracts:
        selected = _selection(ctx.build_inputs.all(contract))
        used = _selection(history.all(contract))
        if not selected and not used:
            raise InvalidPackage(
                f"Both {ctx.ref} and {producer.ref} lack a required {contract.__name__} input"
            )
        if selected.keys() == used.keys():
            continue
        extra = _describe(item for key, item in selected.items() if key not in used)
        missing = _describe(item for key, item in used.items() if key not in selected)
        raise InvalidPackage(
            f"{contract.__name__} mismatch. "
            f"{ctx.ref} selected [{extra}]. {producer.ref} used [{missing}]."
        )
