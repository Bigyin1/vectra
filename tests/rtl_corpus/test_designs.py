"""Resolve and elaborate real designs from the RTL corpus."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from graphlib import TopologicalSorter
from os import environ, getenv
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns, which
from subprocess import run
from typing import cast

import pytest
import yaml  # type: ignore[import-untyped]

from tests.fixture_git import git_repository, git_upstream
from tests.helpers import MANUAL_ORDER, locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.api.rtl import SourceList, source_list
from vectra.api.single_unit import narrow_single_unit, sort_packages, validate_single_unit
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home

pytestmark = pytest.mark.rtl_corpus

_FIXTURES = Path(__file__).parent
_COMMON_CELLS = Ref("pulp.common-cells/1.38.0")
_AXI = Ref("pulp.axi/0.39.8")
_CVA6_DEPENDENCIES = {
    "common_cells": (),
    "axi": ("common_cells",),
    "fpu_div_sqrt_mvp": ("common_cells",),
    "fpnew": ("common_cells", "fpu_div_sqrt_mvp"),
}


@pytest.fixture
def rtl_corpus() -> Path:
    configured = getenv("VECTRA_RTL_CORPUS_DIR")
    root = Path(configured) if configured else Path(__file__).resolve().parents[2] / "rtl-corpus"
    if configured is None and not root.exists():
        pytest.skip("Run bash scripts/fetch-rtl-corpus.sh to prepare the RTL corpus")
    assert root.is_dir(), root
    return root.resolve()


@pytest.fixture
def verilator() -> str:
    executable = which("verilator-cli") or which("verilator")
    assert executable is not None, "Install Verilator to run the RTL corpus tests"
    return executable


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


def _elaborate(
    verilator: str, inputs: SourceList, work_dir: Path, parameters: tuple[str, ...] = ()
) -> None:
    result = run(  # noqa: S603 - Execute the installed Verilator with local corpus inputs.
        [
            verilator,
            "--lint-only",
            "--timing",
            "-Wno-fatal",
            "--top-module",
            inputs.tops[0],
            *parameters,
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
def test_pulp_axi_rtl_corpus(
    rtl_corpus: Path, verilator: str, conan_server: LocalServer, tmp_path: Path
) -> None:
    publisher = Catalog(conan_server.configure(tmp_path / "publisher"))
    _publish_corpus(publisher, rtl_corpus, tmp_path)

    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    consumer = tmp_path / "consumer"
    path = write_rtl_recipe(
        consumer, Ref("pulp.crossbar/1.0"), f"    requires_packages = ({str(_AXI)!r},)\n"
    )
    bench = consumer / "axi_synth_bench.sv"
    copy2(rtl_corpus / "axi" / "test" / bench.name, bench)
    copy2(_FIXTURES / "crossbar.yaml", consumer / "sources.yaml")
    recipe = locked_recipe(reader, path)
    assert isinstance(recipe, RtlRecipe)

    # Without the bench, implicit AXI roots lack their concrete parameter types.
    design = source_list(reader, recipe, target="synth")
    with pytest.raises(InvalidPackage, match="requires a top"):
        validate_single_unit(design)
    files = tuple(file.name for file in design.files)
    assert len(files) == 139
    assert files.index("cf_math_pkg.sv") < files.index("fifo_v3.sv") < files.index("axi_pkg.sv")
    assert files.index("axi_pkg.sv") < files.index("axi_intf.sv") < files.index("axi_lite_xbar.sv")
    assert "axi_test.sv" not in files

    inputs = source_list(reader, recipe, target="lint")
    assert inputs.files == (*design.files, bench)
    assert inputs.tops == ("synth_axi_lite_xbar",)
    _elaborate(verilator, inputs, consumer, ("-GNoSlvMst=2",))


def test_veer_eh1_single_unit_rtl_corpus(rtl_corpus: Path, verilator: str, tmp_path: Path) -> None:
    project = tmp_path / "veer-eh1"
    copytree(rtl_corpus / "veer-eh1", project, ignore=ignore_patterns(".git"))
    config = project / "config"
    run(  # noqa: S603 - Generate the pinned upstream project's RTL configuration.
        [str(project / "configs/veer.config"), "-ahb_lite", "-unset=assert_on"],
        cwd=project,
        env={**environ, "RV_ROOT": str(project), "BUILD_PATH": str(config)},
        check=True,
        timeout=30,
    )

    # The upstream ModelSim target compiles common_defines.vh and the RTL with -mfcu.
    filesets = yaml.safe_load((project / "veer.core").read_text().partition("\n")[2])["filesets"]
    bench = [entry for entry in filesets["tb"]["files"] if isinstance(entry, str)]
    spare = project / "spare_model.sv"
    spare.write_text("module spare_model; endmodule\n", encoding="utf-8")
    manifest = {
        "filesets": {
            "prelude": {"add": ["config/common_defines.vh"]},
            "rtl": {
                "add": [*filesets["rtl"]["files"], *bench, spare.name],
                "incdirs": ["config", "design/include", "design/lib", "testbench"],
            },
        },
        "targets": {"sim": {"filesets": ["prelude", "rtl"], "tops": ["tb_top"]}},
    }
    (project / "sources.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, write_rtl_recipe(project, Ref("chipsalliance.veer-eh1/1.8")))
    inputs = source_list(catalog, recipe, target="sim", config=MANUAL_ORDER)

    assert inputs.files[0] == config / "common_defines.vh"
    assert project / "design/include/veer_types.sv" in inputs.package_files
    for settings in (
        VectraConfig.model_validate({"single_unit": {"ordering": "none"}}),
        VectraConfig.model_validate({"single_unit": {"ordering": "packages"}}),
    ):
        assert source_list(catalog, recipe, target="sim", config=settings) == inputs

    narrowed = narrow_single_unit(sort_packages(inputs))
    assert spare in inputs.files
    assert spare not in narrowed.files
    assert narrowed.files[0] == config / "common_defines.vh"
    _elaborate(verilator, narrowed, project)


@dataclass(frozen=True)
class BenchmarkInputs:
    files: tuple[Path, ...]
    incdirs: tuple[Path, ...]
    defines: tuple[str, ...]

    @classmethod
    def read(cls, filelist: Path) -> BenchmarkInputs:
        entries = [line.strip() for line in filelist.read_text().splitlines() if line.strip()]
        return cls(
            files=tuple(
                (filelist.parent / line).resolve() for line in entries if not line.startswith("+")
            ),
            incdirs=tuple(
                (filelist.parent / line.removeprefix("+incdir+")).resolve()
                for line in entries
                if line.startswith("+incdir+")
            ),
            defines=tuple(
                line.removeprefix("+define+") for line in entries if line.startswith("+define+")
            ),
        )

    def fileset(self, directory: Path) -> dict[str, list[str]]:
        return {
            key: [
                path.relative_to(directory).as_posix()
                for path in paths
                if path.is_relative_to(directory)
            ]
            for key, paths in (("add", self.files), ("incdirs", self.incdirs))
        }


def _benchmark_ref(project: Path, name: str) -> str:
    return f"pulp-{project.name}.{name.replace('_', '-')}/0.2.0"


def _publish_benchmark_dependencies(
    catalog: Catalog,
    project: Path,
    inputs: BenchmarkInputs,
    graph: Mapping[str, Sequence[str]],
) -> None:
    for name in TopologicalSorter(graph).static_order():
        directory = project / "dependencies" / name
        requires = tuple(_benchmark_ref(project, dependency) for dependency in graph[name])
        recipe = write_rtl_recipe(
            directory, Ref(_benchmark_ref(project, name)), f"    requires_packages = {requires!r}\n"
        )
        filesets = {"rtl": inputs.fileset(directory)}
        if name == "cva6":
            filesets["tracing"] = {"add": ["common/local/util/instr_tracer.sv"]}
        manifest = {
            "filesets": filesets,
            "targets": {"default": {"filesets": ["rtl"]}},
        }
        (directory / "sources.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
        git_repository(directory)
        git_upstream(directory, project.parent / f"{project.name}-{name}.git")
        locked_recipe(catalog, recipe, commit=True).publish(catalog)


def _write_benchmark_manifest(project: Path, inputs: BenchmarkInputs, top: str) -> None:
    fileset = {
        key: [path for path in paths if not path.startswith("dependencies/")]
        for key, paths in inputs.fileset(project).items()
    }
    filesets = {"rtl": fileset}
    if top == "cva6":
        # Alphabetical expansion puts ariane and build_config before config.
        pattern = "main/core/include/*_pkg.sv"
        packages = {path.relative_to(project).as_posix() for path in project.glob(pattern)}
        fileset["exclude"] = sorted(packages.difference(fileset["add"]))
        fileset["add"] = [pattern, *(path for path in fileset["add"] if path not in packages)]
        filesets["tracing"] = {"add": ["main/common/local/util/instr_tracer.sv"]}
    manifest = {
        "filesets": filesets,
        "targets": {"synth": {"filesets": ["rtl"], "tops": [top], "defines": list(inputs.defines)}},
    }
    (project / "sources.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")


@pytest.mark.conan_remote
def test_cva6_rtl_corpus(
    rtl_corpus: Path, verilator: str, conan_server: LocalServer, tmp_path: Path
) -> None:
    project = tmp_path / "cva6"
    copytree(rtl_corpus / "eda-benchmarks" / "cva6", project)
    benchmark = BenchmarkInputs.read(project / "variants/default/filelist.f")
    publisher = Catalog(conan_server.configure(tmp_path / "publisher"))
    _publish_benchmark_dependencies(publisher, project, benchmark, _CVA6_DEPENDENCIES)
    _write_benchmark_manifest(project, benchmark, "cva6")

    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    requires = tuple(_benchmark_ref(project, name) for name in ("axi", "common_cells", "fpnew"))
    path = write_rtl_recipe(
        project, Ref(_benchmark_ref(project, "core")), f"    requires_packages = {requires!r}\n"
    )
    recipe = locked_recipe(reader, path)
    assert isinstance(recipe, RtlRecipe)

    inputs = source_list(reader, recipe, target="synth")
    files = tuple(path.name for path in inputs.files)
    assert len(files) == 196
    assert {path for path in inputs.files if path.is_relative_to(project)} == {
        path for path in benchmark.files if not path.is_relative_to(project / "dependencies")
    }
    assert files.count("cf_math_pkg.sv") == 1
    assert files.index("cf_math_pkg.sv") < files.index("axi_pkg.sv") < files.index("cva6.sv")
    assert files.index("div_sqrt_top_mvp.sv") < files.index("fpnew_top.sv") < files.index("cva6.sv")
    assert (
        files.index("config_pkg.sv") < files.index("build_config_pkg.sv") < files.index("cva6.sv")
    )
    assert inputs.tops == ("cva6",)
    assert "TARGET_CV64A6_IMAFDC_SV39" in inputs.defines
    _elaborate(verilator, inputs, project)


def _prepare_cheshire(
    rtl_corpus: Path, conan_server: LocalServer, tmp_path: Path
) -> tuple[Catalog, RtlRecipe]:
    project = tmp_path / "cheshire"
    copytree(rtl_corpus / "eda-benchmarks" / "cheshire", project)
    benchmark = BenchmarkInputs.read(project / "variants/default/filelist.f")
    graph = cast(
        dict[str, list[str]],
        yaml.safe_load((_FIXTURES / "cheshire-dependencies.yaml").read_text()),
    )
    publisher = Catalog(conan_server.configure(tmp_path / "publisher"))
    _publish_benchmark_dependencies(publisher, project, benchmark, graph)
    _write_benchmark_manifest(project, benchmark, "cheshire_synth")

    # Require the top-level branches and let Conan discover their shared inputs.
    transitive = {dependency for dependencies in graph.values() for dependency in dependencies}
    requires = tuple(_benchmark_ref(project, name) for name in graph if name not in transitive)
    reader = Catalog(conan_server.configure(tmp_path / "reader"))
    path = write_rtl_recipe(
        project, Ref(_benchmark_ref(project, "soc")), f"    requires_packages = {requires!r}\n"
    )
    recipe = locked_recipe(reader, path)
    assert isinstance(recipe, RtlRecipe)
    return reader, recipe


@pytest.mark.conan_remote
def test_cheshire_rtl_corpus(
    rtl_corpus: Path,
    verilator: str,
    conan_server: LocalServer,
    tmp_path: Path,
) -> None:
    reader, recipe = _prepare_cheshire(rtl_corpus, conan_server, tmp_path)
    assert len(recipe._resolve(reader).records) == 24

    # Slang rejects a forward reference in dmi_jtag. The target tool accepts it.
    inputs = source_list(reader, recipe, target="synth")
    diagnostics = "\n".join(validate_single_unit(inputs).diagnostics)
    assert "dtmcs_q" in diagnostics
    assert "unknown module 'instr_tracer'" not in diagnostics
    files = tuple(path.name for path in inputs.files)
    assert len(files) == 434
    assert files.count("cf_math_pkg.sv") == files.count("axi_pkg.sv") == 1
    assert sum((path / "axi_stream/typedef.svh").is_file() for path in inputs.incdirs) == 1
    assert files.index("cf_math_pkg.sv") < files.index("axi_pkg.sv") < files.index("idma_pkg.sv")
    # The synthesis wrapper also declares pulp_benchmark_cheshire_pkg.
    assert inputs.files[files.index("cheshire_synth.sv")] in inputs.package_files
    assert (
        files.index("cva6.sv") < files.index("cheshire_synth.sv") < files.index("cheshire_soc.sv")
    )
    _elaborate(verilator, inputs, recipe.lockfile.parent)
