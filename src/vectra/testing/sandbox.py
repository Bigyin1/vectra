"""Disposable Conan server and independent test clients."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import cached_property
from itertools import count
from pathlib import Path

from .._internal.packages.catalog import Catalog
from .server import LocalServer, local_server


class TestEnvironment:
    """Create isolated Conan homes that share a local registry."""

    def __init__(self, server: LocalServer, root: Path, *, timeout: float = 5) -> None:
        self.server = server
        self.root = root.resolve()
        self.timeout = timeout
        self._sequence = count()

    @cached_property
    def catalog(self) -> Catalog:
        """Reuse the default catalog for this test environment."""
        return self.new_catalog()

    def new_catalog(self, *, timeout: float | None = None) -> Catalog:
        """Create a catalog with a separate Conan home and cache."""
        home = self.root / f"client-{next(self._sequence)}"
        return Catalog(
            self.server.configure(home), timeout=self.timeout if timeout is None else timeout
        )


@contextmanager
def environment(root: Path) -> Iterator[TestEnvironment]:
    """Start a Conan server for the duration of a test."""
    root = root.resolve()
    with local_server(root / "server") as server:
        yield TestEnvironment(server, root / "clients")
