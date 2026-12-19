"""Release lock generation and validation using Conan's native commands."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

import pytest
import typer
from requests.exceptions import ConnectionError as HttpConnectionError
from typer.testing import CliRunner
from vectra_rtl.cli import add_slang_command

from tests.helpers import write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.runtime import StageContext
from vectra.api.workspace import Workspace
from vectra.testing.configuration import configured_home
from vectra.tools.cli import add_lock_command


def _lock_app(catalog: Catalog) -> typer.Typer:
    app = typer.Typer()
    add_lock_command(app, catalog_factory=lambda _: catalog)
    add_slang_command(app, catalog_factory=lambda _: catalog)
    return app


def _export_dependency(catalog: Catalog, directory: Path) -> None:
    directory.mkdir()
    (directory / "conanfile.py").write_text(
        "from conan import ConanFile\n\n"
        "class Library(ConanFile):\n"
        "    name = 'demo.dep'\n"
        "    version = '1.0'\n"
    )
    catalog._client.run("export-pkg", str(directory), "--no-remote")


def _consumer(directory: Path) -> Path:
    return write_rtl_recipe(
        directory, Ref("demo.top/1.0"), '    requires_packages = ("demo.dep/1.0",)\n'
    )


def test_lock_uses_the_cache_until_an_update_is_requested(tmp_path: Path) -> None:
    home = configured_home(tmp_path / "conan")
    local = Catalog(home)
    _export_dependency(local, tmp_path / "released")
    local._client.run("remote", "add", "office", "http://127.0.0.1:1")
    app = _lock_app(Catalog(home, remote="office"))
    recipe = _consumer(tmp_path / "consumer")
    runner = CliRunner()

    with patch(
        "requests.sessions.Session.send", side_effect=HttpConnectionError("offline test remote")
    ) as requests:
        cached = runner.invoke(app, ["lock", str(recipe)])
        assert cached.exit_code == 0, cached.output
        requests.assert_not_called()
        lockfile = recipe.with_name("conan.lock")
        original = lockfile.read_bytes()
        assert json.loads(original)["requires"][0].startswith("demo.dep/1.0#")

        update = runner.invoke(app, ["lock", str(recipe), "--update"])
        assert update.exit_code == 1, update.output
        assert "offline test remote" in update.stderr
        requests.assert_called()
        assert lockfile.read_bytes() == original


def test_editable_workspace_uses_the_existing_release_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    _export_dependency(catalog, tmp_path / "released")
    recipe = _consumer(tmp_path / "workspace")
    workspace = Workspace(catalog, recipe.with_name("conanws.yml"))
    workspace.init()
    monkeypatch.chdir(recipe.parent)
    monkeypatch.setenv("CONAN_HOME", str(catalog._client.home))
    examples = Path(__file__).resolve().parents[1] / "examples/stub-flow/src"
    monkeypatch.syspath_prepend(str(examples))

    runner, app = CliRunner(), import_module("vectra_stub_flow.rtl.cli").app
    result = runner.invoke(app, ["lock"])
    assert result.exit_code == 0, result.output
    lockfile = recipe.with_name("conan.lock")
    original = lockfile.read_bytes()
    assert json.loads(original)["requires"][0].startswith("demo.dep/1.0#")

    editable = tmp_path / "working"
    write_rtl_recipe(editable, Ref("demo.dep/1.0"))
    (editable / "editable.sv").write_text("module editable; endmodule\n")
    (editable / "sources.yaml").write_text(
        "filesets: {rtl: {add: [editable.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
    )
    workspace.add(editable)

    result = runner.invoke(app, ["lock"])
    assert result.exit_code == 1, result.output
    assert "Conan editable packages are active: demo.dep/1.0" in result.stderr
    assert lockfile.read_bytes() == original

    result = runner.invoke(app, ["lint"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["sources"] == ["editable.sv"]
    assert lockfile.read_bytes() == original


@pytest.mark.parametrize(
    "group", ["requires", "build-requires", "python-requires", "config-requires"]
)
def test_publication_rejects_old_lock_entries_without_revisions(tmp_path: Path, group: str) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = catalog.read_recipe(_consumer(tmp_path / "consumer"))
    catalog._client.run(
        "lock",
        "add",
        f"--{group}",
        "demo.dep/1.0",
        "--lockfile-out",
        str(recipe.lockfile),
    )

    message = r"dependencies without recipe revisions: demo\.dep/1\.0"
    with pytest.raises(InvalidPackage, match=message):
        catalog.context(recipe, expected=StageContext).publish()
