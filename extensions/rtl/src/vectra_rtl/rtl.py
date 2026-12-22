"""RTL operations on the graph of an existing invocation."""

from vectra.api.errors import InvalidPackage
from vectra.api.runtime import Context, Package
from vectra_rtl import BuildContext, SourceList
from vectra_rtl.providers import DEFAULT_RESOLVER, RtlResolver

from .context import RtlContext
from .sources import _prepared_sources


def sources(
    ctx: Context,
    *,
    root: Package | None = None,
    target: str | None = None,
    resolver: RtlResolver = DEFAULT_RESOLVER,
) -> SourceList:
    """Prepare a local RTL project or a selected dependency's runtime subtree."""
    if root is None:
        if isinstance(ctx, RtlContext):
            return ctx.sources(target=target, resolver=resolver)
        if not resolver.providers:
            raise InvalidPackage("Specify an RTL input as root for this context")
    return _prepared_sources(
        ctx, root, None, target, context=BuildContext(), config=None, resolver=resolver
    )
