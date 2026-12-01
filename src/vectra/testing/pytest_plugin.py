"""Opt-in pytest fixtures: pytest_plugins = ['vectra.testing.pytest_plugin']."""

from collections.abc import Generator, Iterator
from pathlib import Path
from typing import TypedDict

import pytest

from ..api.catalog import Catalog
from ..tools.manifest import ManifestFile
from .sandbox import Sandbox, environment
from .server import LocalServer

_ENVIRONMENT = pytest.StashKey[Sandbox]()


class EnvironmentOptions(TypedDict, total=False):
    """Optional environment settings returned by the vectra_options fixture."""

    projects: Path | None
    repositories: tuple[str, ...]
    namespace: str
    timeout: float


@pytest.fixture
def vectra_options() -> EnvironmentOptions:
    """Override this fixture in conftest.py to configure the test environment."""
    return {}


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    sandbox = item.stash.get(_ENVIRONMENT, None)
    if report.failed and sandbox is not None:
        report.sections.append(("Vectra environment", sandbox.diagnostics()))
    return report


@pytest.fixture
def vectra_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    vectra_options: EnvironmentOptions,
) -> Iterator[Sandbox]:
    """Own the server and fixture directories for one test."""
    monkeypatch.delenv("CONAN_DEFAULT_PROFILE", raising=False)
    monkeypatch.delenv("CONAN_DEFAULT_BUILD_PROFILE", raising=False)
    options = vectra_options.copy()
    projects = options.pop("projects", None)
    repositories = options.pop("repositories", ())
    with environment(tmp_path / "vectra", **options) as sandbox:
        request.node.stash[_ENVIRONMENT] = sandbox
        # Load projects after stashing the environment so setup errors include its paths.
        if projects is not None:
            sandbox.load_projects(request.config.rootpath / projects, repositories=repositories)
        elif repositories:
            raise ValueError("vectra repositories require projects")
        yield sandbox


@pytest.fixture
def vectra_server(vectra_environment: Sandbox) -> LocalServer:
    return vectra_environment.server


@pytest.fixture
def vectra_catalog(vectra_environment: Sandbox) -> Catalog:
    return vectra_environment.catalog


@pytest.fixture
def vectra_project(
    vectra_environment: Sandbox,
    tmp_path: Path,
) -> ManifestFile:
    return vectra_environment.project(
        vectra_environment.ref("consumer"),
        path=tmp_path / "manifest.yml",
    )
