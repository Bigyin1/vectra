"""Resolved paths must remain tied to the project that created the snapshot."""

from pathlib import Path

import pytest

from tests.helpers import locked_recipe
from vectra._internal.packages.catalog import Catalog

pytestmark = pytest.mark.conan_remote


def test_publish_and_lockfile_stay_in_original_project_after_chdir(
    catalog: Catalog,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "result").write_text("first artifact")
    (second / "result").write_text("second artifact")
    monkeypatch.chdir(first)
    path = first / "conanfile.py"
    path.write_text(
        "from vectra.api.recipes import PackageRecipe\nclass Report(PackageRecipe):\n"
        "    pkg_types = ('report',)\n"
        '    name = "test.cpu.be.report"\n    version = "1.0"\n'
        '    outputs = {"result": "result"}\n'
    )
    recipe = locked_recipe(catalog, Path("conanfile.py"))
    graph = catalog.resolve(recipe)
    monkeypatch.chdir(second)
    assert str(graph.root.ref) == str(recipe._package_ref)
    assert not tuple(graph.root.conanfile.dependencies.host.values())
    assert recipe.lockfile == first / "conan.lock"
    assert not (second / "conan.lock").exists()
    published = catalog.publish(recipe)
    assert published.files["result"].read_text() == "first artifact"
