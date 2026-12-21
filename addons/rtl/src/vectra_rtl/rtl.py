"""RTL operations on the graph of an existing invocation."""

from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Context, Package
from vectra_rtl import RtlSources, SourceList

from .context import RtlContext, dependency_sources


def sources(
    ctx: Context,
    *,
    root: Package | None = None,
    target: str | None = None,
    exclude_macros: bool = False,
) -> SourceList:
    """Prepare a local RTL project or a selected dependency's runtime subtree."""
    if root is None:
        if not isinstance(ctx, RtlContext):
            raise InvalidPackage("Specify an RTL input as root for this context")
        return ctx.sources(target=target, exclude_macros=exclude_macros)
    design = root if isinstance(root, RtlSources) else root.interface(RtlSources)
    return dependency_sources(ctx, design, target=target, exclude_macros=exclude_macros)
