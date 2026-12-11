"""Resolve and elaborate a real PULP AXI consumer from published RTL packages."""

from __future__ import annotations

from os import getenv
from pathlib import Path
from shutil import copy2, copytree, which
from subprocess import run

import pytest

from tests.fixture_git import git_repository, git_upstream
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.api.rtl import SourceList, source_list
from vectra.testing import LocalServer

_FIXTURES = Path(__file__).with_name("rtl_corpus")
_COMMON_CELLS = Ref("pulp.common-cells/1.38.0")
_AXI = Ref("pulp.axi/0.39.8")


@pytest.fixture
def pulp_corpus() -> Path:
    configured = getenv("VECTRA_RTL_CORPUS_DIR")
    root = Path(configured) if configured else Path(__file__).resolve().parents[1] / "rtl-corpus"
    if configured is None and not root.exists():
        pytest.skip("Run bash scripts/fetch-rtl-corpus.sh to prepare the RTL corpus")
    assert (root / "axi" / "test" / "axi_synth_bench.sv").is_file(), root
    assert (root / "common_cells" / "src" / "fifo_v3.sv").is_file(), root
    return root.resolve()


def _publish(catalog: Catalog, recipe: Path, upstream: Path) -> None:
    project = recipe.parent
    for directory in ("src", "include"):
        copytree(upstream / directory, project / directory)
    copy2(upstream / "LICENSE", project / "LICENSE")
    copy2(_FIXTURES / f"{upstream.name}.yaml", project / "sources.yaml")
    git_repository(project)
    git_upstream(project, project.with_suffix(".git"))
    locked_recipe(catalog, recipe, commit=True).publish(catalog)


def _publish_corpus(catalog: Catalog, corpus: Path, directory: Path) -> None:
    cells = write_rtl_recipe(directory / "common-cells", _COMMON_CELLS)
    _publish(catalog, cells, corpus / "common_cells")
    axi = write_rtl_recipe(
        directory / "axi", _AXI, f"    requires_packages = ({str(_COMMON_CELLS)!r},)\n"
    )
    _publish(catalog, axi, corpus / "axi")


def _lint_crossbar(verilator: str, inputs: SourceList, work_dir: Path) -> None:
    result = run(  # noqa: S603 - Execute the installed Verilator with local corpus inputs.
        [
            verilator,
            "--lint-only",
            "--timing",
            "-Wno-fatal",
            "--top-module",
            inputs.tops[0],
            "-GNoSlvMst=2",
            *(f"-I{path}" for path in inputs.incdirs),
            *(f"-D{define}" for define in inputs.defines),
            *map(str, inputs.files),
        ],
        cwd=work_dir,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.conan_remote
def test_pulp_axi_rtl_corpus(pulp_corpus: Path, conan_server: LocalServer, tmp_path: Path) -> None:
    verilator = which("verilator")
    assert verilator is not None, "Install Verilator to run the RTL corpus test"

    publisher = Catalog(conan_server.configure(tmp_path / "publisher"))
    _publish_corpus(publisher, pulp_corpus, tmp_path)

    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    consumer = tmp_path / "consumer"
    path = write_rtl_recipe(
        consumer, Ref("pulp.crossbar/1.0"), f"    requires_packages = ({str(_AXI)!r},)\n"
    )
    bench = consumer / "axi_synth_bench.sv"
    copy2(pulp_corpus / "axi" / "test" / bench.name, bench)
    copy2(_FIXTURES / "crossbar.yaml", consumer / "sources.yaml")
    recipe = locked_recipe(reader, path)
    assert isinstance(recipe, RtlRecipe)

    design = source_list(reader, recipe, target="synth")
    files = tuple(file.name for file in design.files)
    assert len(files) == 139
    assert files.index("cf_math_pkg.sv") < files.index("fifo_v3.sv") < files.index("axi_pkg.sv")
    assert files.index("axi_pkg.sv") < files.index("axi_intf.sv") < files.index("axi_lite_xbar.sv")
    assert "axi_test.sv" not in files

    inputs = source_list(reader, recipe, target="lint")
    assert inputs.files == (*design.files, bench)
    assert inputs.tops == ("synth_axi_lite_xbar",)
    _lint_crossbar(verilator, inputs, consumer)
