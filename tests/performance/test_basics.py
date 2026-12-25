"""Basic timings for dependency installation and RTL package ordering."""

from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]
from pytest_benchmark.fixture import BenchmarkFixture

from tests.helpers import locked_recipe
from tests.rtl_corpus.projects import resolve
from tests.sandbox import Sandbox
from vectra._internal.packages.install import install
from vectra._internal.packages.records import Ref
from vectra._internal.rtl.resolution.ordering import sort_packages
from vectra.testing import LocalServer

pytestmark = pytest.mark.performance


@pytest.mark.conan_remote
def test_cached_install(
    benchmark: BenchmarkFixture, conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path)
    env.publish(
        env.package(
            Ref("demo.cpu.be.result/1.0"), pkg_types=("pnr",), files={"layout.gds": "layout"}
        )
    )
    reader = env.new_catalog()
    recipe = tmp_path / "conanfile.py"
    recipe.write_text(
        "from vectra.api.recipes import PackageRecipe\n"
        "class Design(PackageRecipe):\n"
        "    pkg_types = ('fixture',)\n"
        "    name = 'demo.soc.be'\n"
        "    version = '1.0'\n"
        "    requires = 'demo.cpu.be.result/1.0'\n"
    )
    project = locked_recipe(reader, recipe)

    manifest = benchmark.pedantic(install, args=(reader, project), warmup_rounds=1, rounds=3)
    (entry,) = yaml.safe_load(manifest.read_text())["inputs"]["pnr"]
    assert entry["ref"].startswith("demo.cpu.be.result/1.0#")
    assert Path(entry["artifacts"]["layout.gds"][0]).read_text() == "layout"


def test_reverse_package_chain(benchmark: BenchmarkFixture, tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "package-chain", size=16)
    ordered = benchmark.pedantic(sort_packages, args=(inputs,), warmup_rounds=1, rounds=5)
    assert ordered.files == inputs.files[::-1]
    assert ordered.package_files == ordered.files[:-1]
