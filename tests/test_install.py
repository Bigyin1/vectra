"""End-to-end installation, publication and RTL command examples."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml  # type: ignore[import-untyped]
from typer.testing import CliRunner

from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.install import install
from vectra._internal.packages.records import Ref
from vectra._internal.rtl.inputs import source_list
from vectra._internal.rtl.tools.simulation import Simulator, run_simulation
from vectra.testing import LocalServer
from vectra.tools.main import app


def _cli(catalog: Catalog, project: Path, *args: str) -> str:
    result = CliRunner().invoke(
        app,
        [
            "--conan-home",
            str(catalog._client.home),
            *args,
            "--recipe",
            str(project / "conanfile.py"),
        ],
    )
    assert result.exit_code == 0, (result.output, result.exception)
    return result.stdout.strip()


def _check_dft_output(entry: dict[str, object]) -> None:
    artifacts = entry["artifacts"]
    assert isinstance(artifacts, dict) and set(artifacts) == {"dft_rtl"}
    (directory,) = artifacts["dft_rtl"]
    rtl = Path(directory)
    assert rtl.is_dir() and not (rtl / "sources.yaml").exists()
    listing = (rtl / "sources.f").read_text().splitlines()
    assert listing == ["lib/scan_pkg.sv", "dft.sv"]
    assert all((rtl / name).is_file() for name in listing)
    if compiler := shutil.which("verilator"):
        subprocess.run(  # noqa: S603
            [compiler, "--lint-only", "--top-module", "soc", "-f", "sources.f"],
            cwd=rtl,
            check=True,
        )


def _publish_demo(env: Sandbox) -> Path:
    git = ("stdlib/rtl", "irq-router/rtl", "cpu/rtl", "soc/rtl")
    projects = env.load_projects(Path("examples/projects"), repositories=git)
    stages = ("rtl", "dft/dft-rtl", "backend/synth", "dft/scan-tcl", "backend/route", "dft/dft-sim")
    for name in (
        "stdlib/rtl",
        "irq-router/rtl",
        "techlib",
        "sram-256x32",
        "sram-512x64",
        "backend-scripts",
        *(f"{block}/{stage}" for block in ("cpu", "soc") for stage in stages),
    ):
        directory = projects / name
        recipe = locked_recipe(env.catalog, directory / "conanfile.py", commit=name in git)
        if name == "cpu/backend/route":
            assert "demo.cpu.be.result" in _cli(env.catalog, directory, "publish")
        else:
            env.catalog.publish(recipe)
    return projects / "soc"


def _check_rtl_manifest(client: Catalog, project: Path) -> None:
    with (
        trace_operations() as trace,
        patch(
            "vectra._internal.rtl.sources.manifest.SourcesManifest.load", side_effect=AssertionError
        ),
    ):
        manifest = Path(_cli(client, project, "install", "--dev"))
    assert [cmd[0] for cmd in trace.commands] == ["install"]
    assert manifest == project / ".vectra/inputs.yaml"
    groups = yaml.safe_load(manifest.read_text())["inputs"]
    (backend,) = groups.pop("pnr")
    assert backend["scope"] == "dev"
    assert backend["name"] == "demo.cpu.be.result"
    assert backend["pkg_types"] == ["pnr"] and backend["direct"]
    assert backend["version"] == "3.0"
    assert backend["ref"] == f"demo.cpu.be.result/3.0#{backend['revision']}"
    assert Path(backend["artifacts"]["gds"][0]).is_file()

    assert set(groups) == {"rtl", "soft-ip", "hard-macro", "compiled-memory", "techlib"}
    names = [entry["name"] for entry in groups["rtl"]]
    assert len(set(names)) == len(names) == 6
    assert names.index("demo.stdlib") < names.index("demo.cpu")
    (cpu,) = groups["hard-macro"]
    assert cpu in groups["rtl"] and cpu["direct"]
    assert cpu["scope"] == "runtime" and cpu["artifacts"] == {}
    assert (Path(cpu["source"]) / "cpu.sv").is_file()
    assert len(groups["compiled-memory"]) == 2
    for group in ("compiled-memory", "techlib"):
        for entry in groups[group]:
            assert entry["scope"] == "runtime"
            assert set(entry["artifacts"]) == {"rtl", "gds", "liberty", "lef"}
            assert (Path(entry["source"]) / "sources.yaml").is_file()
            assert all(
                Path(path).is_file() for paths in entry["artifacts"].values() for path in paths
            )

    assert Path(_cli(client, project, "install")) == manifest
    assert yaml.safe_load(manifest.read_text())["inputs"] == groups


def _check_dft_inputs(client: Catalog, dft: Path) -> None:
    with (
        trace_operations() as installation,
        patch(
            "vectra._internal.rtl.sources.manifest.SourcesManifest.load", side_effect=AssertionError
        ),
    ):
        manifest = Path(_cli(client, dft, "install"))
    assert [cmd[0] for cmd in installation.commands] == ["install"]
    rtl = yaml.safe_load(manifest.read_text())["inputs"]["rtl"]
    (soc,) = [item for item in rtl if item["direct"]]
    assert soc == rtl[-1] and soc["name"] == "demo.soc"
    assert len(rtl) == 7
    assert all("synth_rtl" not in entry["artifacts"] for entry in rtl)
    assert not (manifest.parent / "rtl").exists()
    listing_path = manifest.parent / "sources.f"
    _cli(
        client, dft, "rtl", "sources", "--input", "demo.soc", "-t", "synth", "-o", str(listing_path)
    )
    listing = listing_path.read_text()
    assert "+define+SOC_SYN" in listing.splitlines()
    assert "cpu.sv" in listing and "soc_tb.sv" not in listing
    if compiler := shutil.which("verilator"):
        subprocess.run(  # noqa: S603
            [compiler, "--lint-only", "--top-module", "soc", "-f", "sources.f"],
            cwd=listing_path.parent,
            check=True,
        )
    assert (Path(soc["source"]) / "soc.sv").is_file()
    assert not {"team", "type", "component", "namespace"}.intersection(soc)
    with trace_operations() as trace:
        result = yaml.safe_load(
            _cli(
                client,
                dft,
                "rtl",
                "sources",
                "--input",
                "demo.soc",
                "-t",
                "synth",
                "--format",
                "yaml",
            )
        )
    assert [cmd[0] for cmd in trace.commands] == ["install"]
    cpu = _cli(client, dft, "rtl", "sources", "--input", "demo.cpu", "-t", "synth")
    assert "cpu.sv" in cpu and "soc.sv" not in cpu
    with pytest.raises(InvalidPackage, match=r"RTL input named missing"):
        source_list(client, client.read_recipe(dft / "conanfile.py"), input_name="missing")
    assert result["tops"] == ["soc"]
    assert "cpu.sv" in {Path(p).name for p in result["files"]}
    assert Path(result["files"][-1]).name == "soc.sv"


def _check_verilator(catalog: Catalog, project: Path, expected: tuple[str, ...]) -> None:
    args = ["verilator", "sim"]
    if not shutil.which("verilator"):
        args.append("--setup-only")
    paths = _cli(catalog, project, *args).splitlines()
    for top, path in zip(expected, paths, strict=True):
        folder = project / ".vectra/verilator/sim" / top
        assert Path(path) == folder
        edam = json.loads((folder / "edam.json").read_text())
        assert edam["toplevel"] == top
        assert edam["flow_options"]["mode"] == "binary"
        if "--setup-only" not in args:
            assert (folder / f"V{top}").is_file()


@pytest.mark.conan_remote
def test_demo_install_and_sources(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path)
    soc = _publish_demo(env)
    client = env.new_catalog()
    with patch("pyslang.driver.Driver", side_effect=AssertionError("unexpected analysis")):
        _check_rtl_manifest(client, soc / "rtl")
        trace = _cli(client, soc / "rtl", "rtl", "sources", "-t", "sim-trace")
        assert "+define+IRQ_ROUTER_TRACE" in trace
        quiet = _cli(
            client, soc / "rtl", "rtl", "sources", "-t", "sim-trace", "--flag", "irq_trace=false"
        )
        assert "+define+IRQ_ROUTER_TRACE" not in quiet
        assert "demo.cpu.be.result" not in _cli(client, soc / "rtl", "tree")
        assert "demo.cpu.be.result/3.0 [dev]" in _cli(client, soc / "rtl", "tree", "--dev")
        manifest = Path(_cli(client, soc / "backend/synth", "install"))
        groups = yaml.safe_load(manifest.read_text())["inputs"]
        assert set(groups) == {"pnr", "dft-rtl", "compiled-memory", "techlib", "scripts", "rtl"}
        assert len(groups["compiled-memory"]) == 2
        assert all(item["scope"] == "build" for group in groups.values() for item in group)
        assert groups["pnr"][0]["ref"].startswith("demo.cpu.be.result/3.0#")
        (output,) = groups.pop("dft-rtl")
        _check_dft_output(output)
        assert all(
            Path(path).is_file()
            for entries in groups.values()
            for entry in entries
            for files in entry["artifacts"].values()
            for path in files
        )
        _check_dft_inputs(client, soc / "dft/dft-rtl")
        _check_verilator(client, soc / "rtl", ("soc_tb", "soc_trace_tb"))


@pytest.mark.conan_remote
def test_manual_tops_and_simulators(catalog: Catalog, tmp_path: Path) -> None:
    path = write_rtl_recipe(tmp_path, Ref("ip.test.rtl/1.0"))
    locked_recipe(catalog, path)
    installed = Path(_cli(catalog, tmp_path, "install"))
    assert yaml.safe_load(installed.read_text()) == {"inputs": {}}
    (tmp_path / "tb_auto.sv").write_text("module bench; initial $finish; endmodule\n")
    manifest = tmp_path / "sources.yaml"
    manifest.write_text("filesets: {rtl: [tb_auto.sv]}\ntargets: {sim: {filesets: [rtl]}}\n")
    data = yaml.safe_load(
        _cli(catalog, tmp_path, "rtl", "sources", "-t", "sim", "--format", "yaml")
    )
    assert not data["tops"]
    assert _cli(catalog, tmp_path, "rtl", "sources") == data["files"][0]
    args = ("sim", "bench", "--setup-only")
    folder = Path(_cli(catalog, tmp_path, "xcelium", *args))
    assert "-top\nbench\n" in (folder / "xrun.f").read_text()
    assert data["files"][0] in (folder / "Makefile").read_text()
    manifest.write_text(
        manifest.read_text().replace("filesets: [rtl]", "filesets: [rtl], tops: [bench]")
    )
    _check_verilator(catalog, tmp_path, ("bench",))

    manifest.write_text("targets: {smoke: {}, synth: {}}\n")
    result = CliRunner().invoke(
        app, ["--conan-home", str(catalog._client.home), "rtl", "sources", "--recipe", str(path)]
    )
    assert result.exit_code == 1
    assert "Select an RTL target with -t: smoke, synth" in result.stderr


@pytest.mark.conan_remote
def test_verilator_generated_project(catalog: Catalog, tmp_path: Path) -> None:
    locked_recipe(catalog, write_rtl_recipe(tmp_path, Ref("demo.sim/1.0")))
    (tmp_path / "sources.yaml").write_text(
        "filesets:\n  tb:\n    select:\n      flags.eda_vendor: {verilator: [bench.sv]}\n"
        "targets:\n  smoke:\n    filesets: [tb]\n    tops: [bench]\n"
        "    hooks: {pre_run: [prepare], post_run: [check]}\n"
        "    defines: [WIDTH=8]\n    tools:\n      verilator:\n"
        "        verilator_options: [--assert]\n        run_options: ['+message=one $two']\n"
        "scripts:\n  prepare: {cmd: [touch, input.hex]}\n  check: {cmd: [mv, input.hex, done]}\n"
    )
    (tmp_path / "bench.sv").write_text(
        "module bench; initial begin\n"
        '  if (!$test$plusargs("message=one $two")) $fatal(1, "missing argument");\n'
        '  if (`WIDTH != 8) $fatal(1, "unexpected width");\n'
        '  $display("bench passed"); $finish; end endmodule\n'
    )
    folder = Path(_cli(catalog, tmp_path, "verilator", "sim", "-t", "smoke", "--setup-only"))
    assert not (folder / "Vbench").exists()
    listing = (folder / "vectra_bench.vc").read_text().splitlines()
    assert {"--binary", "--assert", "+define+WIDTH=8", str(tmp_path / "bench.sv")} <= set(listing)
    assert "'+message=one $$two'" in (folder / "Makefile").read_text()
    if shutil.which("verilator"):
        make = shutil.which("make")
        assert make
        result = subprocess.run(  # noqa: S603 - Execute the generated fixture project.
            [make, "-B"], cwd=folder, check=False, text=True, capture_output=True
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "bench passed" in result.stdout
        assert (folder / "done").exists()
        (folder / "done").unlink()
        binary = folder / "Vbench"
        built = binary.stat().st_mtime_ns
        _cli(catalog, tmp_path, "verilator", "sim", "-t", "smoke", "--run-only")
        assert binary.stat().st_mtime_ns == built
        assert (folder / "done").exists()


@pytest.mark.parametrize("mode", ["elab", "gui"])
def test_verilator_only_supports_sim(tmp_path: Path, mode: str) -> None:
    from vectra._internal.rtl.model import SourceList
    from vectra._internal.rtl.tools.edam import SimulationMode

    result = CliRunner().invoke(app, ["verilator", mode, "--help"])
    assert result.exit_code == 2
    with pytest.raises(InvalidPackage, match=f"Verilator does not support {mode}"):
        run_simulation(
            SourceList((tmp_path / "bench.sv",), "sim"),
            "bench",
            tmp_path,
            tool=Simulator.VERILATOR,
            mode=SimulationMode(mode),
            setup_only=True,
        )


def _publish_layout(catalog: Catalog, directory: Path, shared: Path, *, inline: bool) -> None:
    directory.mkdir()
    path = directory / "conanfile.py"
    outputs = {
        "layout": {"path": str(shared), "external": True},
        "liberty": "*.lib",
        "models": {"directory": "generated/models"},
        "reports": {"path": "*.rpt", "required": False},
    }
    declaration = outputs if inline else "release.yaml"
    path.write_text(
        "from vectra.api import PackageRecipe\n"
        'class Layout(PackageRecipe):\n    pkg_types = ("layout",)\n'
        '    name = "demo.foo.be.result"\n'
        f'    version = "2.0"\n    outputs = {declaration!r}\n'
    )
    recipe = locked_recipe(catalog, path)
    install(catalog, recipe)
    if not inline:
        (directory / "release.yaml").write_text(yaml.safe_dump({"artifacts": outputs}))
    models = directory / "generated/models/cells"
    models.mkdir(parents=True)
    (models / "cell.v").write_text("module cell_model; endmodule")
    for library in ("slow.lib", "fast.lib"):
        (directory / library).write_text(library)
    with pytest.raises(InvalidPackage, match="Missing required artifact"):
        catalog.publish(recipe)
    shared.write_text("GDS")
    catalog.publish(recipe)


@pytest.mark.conan_remote
@pytest.mark.parametrize("inline", [False, True], ids=["manifest", "inline"])
def test_external_and_optional_outputs(
    conan_server: LocalServer, tmp_path: Path, *, inline: bool
) -> None:
    env = Sandbox(conan_server, tmp_path)
    shared = tmp_path / "shared.gds"
    _publish_layout(env.catalog, tmp_path / "layout", shared, inline=inline)
    client = env.new_catalog()
    consumer = tmp_path / "conanfile.py"
    consumer.write_text(
        "from vectra.api.recipes import PackageRecipe\n"
        'class Top(PackageRecipe):\n    pkg_types = ("consumer",)\n    name = "demo.top.be"\n'
        '    version = "1.0"\n    requires = "demo.foo.be.result/2.0"\n'
    )
    project = locked_recipe(client, consumer)
    output = install(client, project, output_dir=tmp_path)
    assert output == tmp_path / "inputs.yaml"
    (entry,) = yaml.safe_load(output.read_text())["inputs"]["layout"]
    artifacts = entry["artifacts"]
    assert [Path(file).read_text() for file in artifacts.pop("liberty")] == ["fast.lib", "slow.lib"]
    (models,) = artifacts.pop("models")
    assert (Path(models) / "cells/cell.v").read_text() == "module cell_model; endmodule"
    assert not (Path(models) / "sources.f").exists()
    assert artifacts == {"layout": [str(shared)], "reports": []}
    shared.unlink()
    with pytest.raises(InvalidPackage, match="Missing"):
        install(client, project)


@pytest.mark.parametrize("setting", ["timescale: bogus", "unknown: true", "local_only: 'false'"])
def test_slang_config_only_affects_explicit_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str
) -> None:
    from vectra.testing.configuration import configured_home

    monkeypatch.chdir(tmp_path)
    catalog = Catalog(configured_home(tmp_path / "home"))
    path = write_rtl_recipe(tmp_path, Ref("demo.core.rtl/1.0"))
    locked_recipe(catalog, path)
    (tmp_path / "sources.yaml").write_text(
        "filesets: {rtl: [a.sv, b.svh, c.svh], vendor: {blackbox: true, files: [device.sv]}}\n"
        "targets:\n  synth:\n    filesets: [rtl, vendor]\n"
        f"    tools:\n      slang: {{{setting}}}\n"
    )
    (tmp_path / "a.sv").write_text("module a; endmodule")
    (tmp_path / "b.svh").write_text("package b; import c::*; endpackage")
    (tmp_path / "c.svh").write_text("package c; endpackage")
    (tmp_path / "device.sv").write_text("package protected_device; endpackage")
    lines = _cli(catalog, tmp_path, "rtl", "sources").splitlines()
    assert [Path(line).name for line in lines] == ["c.svh", "b.svh", "a.sv", "device.sv"]
    result = CliRunner().invoke(app, ["--conan-home", str(catalog._client.home), "slang", "a"])
    assert result.exit_code == 1 and setting.split(":")[0] in result.stderr


def test_edam_and_native_arguments_include_libraries(tmp_path: Path) -> None:
    from vectra._internal.rtl.formats import file_list
    from vectra._internal.rtl.model import SourceList
    from vectra._internal.rtl.tools.edam import to_edam

    file = tmp_path / "a.v"
    lib = tmp_path / "cells.v"
    inputs = SourceList(
        (file,),
        "sim",
        vlibs=(lib, tmp_path),
        incdirs=(tmp_path,),
        defines=("WORD=8", "FAST"),
    )
    run_simulation(inputs, "top", tmp_path, tool=Simulator.VERILATOR, setup_only=True)
    edam = json.loads((tmp_path / "edam.json").read_text())
    assert edam["flow_options"]["verilator_options"] == [
        f"+incdir+{tmp_path}",
        "+define+WORD=8",
        "+define+FAST",
        "-v",
        str(lib),
        "-y",
        str(tmp_path),
    ]
    assert file_list(inputs).splitlines() == [
        f"+incdir+{tmp_path}",
        "+define+WORD=8",
        "+define+FAST",
        str(file),
        f"-v {lib}",
        f"-y {tmp_path}",
    ]
    with pytest.raises(InvalidPackage, match="define"):
        to_edam(SourceList((file,), "sim", defines=("A=2", "A=3")), top="top")
    with pytest.raises(InvalidPackage, match="Unsupported"):
        to_edam(SourceList((tmp_path / "a.txt",), "sim"), top="top")
    with pytest.raises(InvalidPackage, match="newline"):
        file_list(SourceList((file,), "sim", defines=("A\nB",)))


@pytest.mark.parametrize(
    "spec",
    [
        "artifacts: {rtl: {directory: .}}",
        "artifacts: {rtl: {directory: 'generated/*'}}",
        "artifacts: {rtl: {directory: ../out}}",
        "artifacts: {rtl: {directory: out, external: true}}",
        "artifacts: {gds: {path: ../outside.gds}}",
        "artifacts: {gds: {path: out, destination: ../outside.gds}}",
        "artifacts: {gds: {path: '*.gds', destination: layout.gds}}",
        "artifacts: {gds: {path: out, destination: same}, lef: same}",
        "artifacts: {gds: {path: relative.gds, external: true}}",
        "artifacts: {gds: {path: out, optional: true}}",
        "artifacts: {gds: {path: out}, gds: {path: other}}",
        "artifacts: {'bad/role': {path: f}}",
    ],
)
def test_outputs_reject_bad_selections(tmp_path: Path, spec: str) -> None:
    from vectra._internal.publication import PackageInput
    from vectra._internal.publication.outputs import collect_outputs

    for name in ("out", "same"):
        (tmp_path / name).touch()
    (tmp_path / "outputs.yaml").write_text(spec)
    with pytest.raises(InvalidPackage):
        collect_outputs(
            PackageInput(Ref("demo.block.be/1.0"), pkg_types=("fixture",)), tmp_path, "outputs.yaml"
        )


def test_directory_must_supply_packaged_files(tmp_path: Path) -> None:
    from vectra._internal.publication import PackageInput
    from vectra._internal.publication.outputs import collect_outputs

    record = PackageInput(Ref("demo.block.dft.output/1.0"), pkg_types=("fixture",))
    outputs = {"dft_rtl": {"directory": "rtl"}}
    rtl = tmp_path / "rtl"
    with pytest.raises(InvalidPackage, match=r"Missing required directory.*dft_rtl"):
        collect_outputs(record, tmp_path, outputs)
    rtl.mkdir()
    with pytest.raises(InvalidPackage, match="contains no files"):
        collect_outputs(record, tmp_path, outputs)
    (rtl / "top.sv").touch()
    collect_outputs(record, tmp_path, outputs)
    assert record._metadata()["roles"] == {"dft_rtl": {"directory": "rtl"}}
    (rtl / "link").symlink_to(tmp_path)
    with pytest.raises(InvalidPackage, match="symbolic links"):
        collect_outputs(record, tmp_path, outputs)


@pytest.mark.conan_remote
def test_replay_prepared_tops_without_recipe_or_generation(
    catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recipe = write_rtl_recipe(tmp_path, Ref("demo.replay/1.0"))
    locked_recipe(catalog, recipe)
    (tmp_path / "bench.sv").touch()
    manifest = tmp_path / "sources.yaml"
    manifest.write_text(
        "filesets: {tb: [bench.sv]}\n"
        "targets:\n  smoke:\n    filesets: [tb]\n    tops: [second, first]\n"
        "    tools: {xcelium: {run_options: ['+seed=7']}}\n"
    )
    tool = tmp_path / "xrun"
    tool.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> args\n')
    tool.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    _cli(catalog, tmp_path, "xcelium", "elab", "stale", "-t", "smoke")
    paths = _cli(catalog, tmp_path, "xcelium", "elab", "-t", "smoke").splitlines()
    second, first = map(Path, paths)
    assert [second.name, first.name] == ["second", "first"]
    for folder in (second, first):
        (folder / "args").unlink()
        (folder / "edam.json").unlink()

    recipe.unlink()
    manifest.unlink()
    (tmp_path / "conan.lock").unlink()
    (tmp_path / "bench.sv").unlink()
    args = ("xcelium", "gui", "-t", "smoke", "--run-only")
    with patch("vectra.tools._simulation.catalog_for_context", side_effect=AssertionError):
        assert _cli(catalog, tmp_path, *args).splitlines() == paths
        (first / ".vectra-elab").unlink()
        result = CliRunner().invoke(app, [*args, "--recipe", str(recipe)])
        assert result.exit_code == 1
        assert f"No successful build in {first}" in result.stderr
        (first.parent / "tops.txt").unlink()
        assert _cli(catalog, tmp_path, *args, "second") == str(second)
    for folder, count in ((second, 2), (first, 1)):
        assert (folder / "args").read_text().splitlines() == ["-R", "-gui", "+seed=7"] * count
        assert not (folder / "edam.json").exists()


@pytest.mark.conan_remote
def test_xcelium_modes(catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recipe = write_rtl_recipe(tmp_path, Ref("demo.sim/1.0"))
    locked_recipe(catalog, recipe)
    (tmp_path / "bench.sv").write_text("module first; endmodule\nmodule second; endmodule\n")
    (tmp_path / "inc").mkdir()
    (tmp_path / "models").mkdir()
    (tmp_path / "cells.v").touch()
    (tmp_path / "sources.yaml").write_text(
        "filesets: {tb: {files: [bench.sv], incdirs: [inc], vlibs: [cells.v, models]}}\n"
        "targets:\n  sim:\n    filesets: [tb]\n    tops: [first, second]\n"
        "    defines: [FAST, WIDTH=8]\n    tools:\n"
        "      slang: {single_unit: false, tool_cwd: /does/not/exist}\n"
        "      xcelium:\n        xrun_options: [-access, +rwc]\n"
        "        run_options: [+seed=42, '+label=one $two']\n"
    )
    executable = tmp_path / "xrun"
    executable.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> actual-args\n')
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    flags = ["+seed=42", "+label=one $two", "+trace", "+label=three $four"]
    for mode, runs in (("sim", ["-R", *flags]), ("elab", []), ("gui", ["-R", "-gui", *flags])):
        args = ("xcelium", mode, "--xrun_options=-timescale 1ns/1ps", "--xrun_options=-quiet")
        folders = _cli(catalog, tmp_path, *args, "--setup-only").splitlines()
        for top, path in zip(("first", "second"), folders, strict=True):
            folder = tmp_path / ".vectra/xcelium/sim" / top
            assert Path(path) == folder
            _check_xcelium_project(folder, tmp_path, top)
            assert not (folder / "actual-args").exists()
        first = Path(
            _cli(catalog, tmp_path, *args, "first", "--run_options=+trace '+label=three $four'")
        )
        assert first == Path(folders[0])
        actual = (first / "actual-args").read_text().splitlines()
        assert actual == ["-elaborate", "-f", "xrun.f", str(tmp_path / "bench.sv"), *runs]
        assert not (Path(folders[1]) / "actual-args").exists()
        (first / "actual-args").unlink()
        if runs:
            _cli(catalog, tmp_path, "xcelium", mode, "first", "--run-only", "--run_options=+replay")
            assert (first / "actual-args").read_text().splitlines() == [*runs[:-2], "+replay"]
            (first / "actual-args").unlink()


def _check_xcelium_project(folder: Path, root: Path, top: str) -> None:
    edam = json.loads((folder / "edam.json").read_text())
    assert edam["toplevel"] == top
    assert edam["flow_options"]["tool"] == "xcelium"
    assert edam["flow_options"]["xrun_options"][-5:] == [
        "-access",
        "+rwc",
        "-timescale",
        "1ns/1ps",
        "-quiet",
    ]
    assert "-enable_cmdline_define_redefinition" not in (folder / "Makefile").read_text()
    assert not (folder / "run.sh").exists()
    assert not (folder / "sources.f").exists()
    assert (folder / "xrun.f").read_text().splitlines() == [
        "-64bit",
        "-sv",
        "-top",
        top,
        f"+incdir+{root}/inc",
        "+define+FAST",
        "+define+WIDTH=8",
        "-v",
        str(root / "cells.v"),
        "-y",
        str(root / "models"),
        "-access",
        "+rwc",
        "-timescale",
        "1ns/1ps",
        "-quiet",
    ]


@pytest.mark.conan_remote
def test_vcs_modes(catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    locked_recipe(catalog, write_rtl_recipe(tmp_path, Ref("demo.sim/1.0")))
    for name in ("before.v", "bench.sv", "cells.v"):
        (tmp_path / name).touch()
    (tmp_path / "inc").mkdir()
    (tmp_path / "models").mkdir()
    (tmp_path / "sources.yaml").write_text(
        "filesets:\n  tb:\n    files: [before.v]\n"
        "    incdirs: [inc]\n    vlibs: [cells.v, models]\n"
        "    select:\n      flags.eda_vendor: {synopsys: [bench.sv]}\n"
        "targets:\n  smoke:\n    filesets: [tb]\n    tops: [first, second]\n"
        "    defines: [FAST, WIDTH=8]\n    tools:\n"
        "      xcelium: {single_unit: false}\n"
        "      vcs:\n        vcs_options: [-timescale=1ns/1ps]\n"
        "        run_options: [+seed=42, '+label=one $two']\n"
    )
    executable = tmp_path / "vcs"
    executable.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" > build-args\n'
        "cat > simv <<'END'\n#!/bin/sh\n"
        'printf "%s\\n" "$@" > run-args\nEND\nchmod +x simv\n'
    )
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    for mode in ("elab", "sim", "gui"):
        args = ("vcs", mode, "-t", "smoke")
        paths = _cli(catalog, tmp_path, *args, "--setup-only").splitlines()
        for top, path in zip(("first", "second"), paths, strict=True):
            folder = tmp_path / ".vectra/vcs/smoke" / top
            assert Path(path) == folder
            _check_vcs_project(folder, tmp_path, top, mode)
            assert not (folder / "build-args").exists()

        first = Path(_cli(catalog, tmp_path, *args, "first"))
        assert first == Path(paths[0])
        assert (first / "build-args").read_text().splitlines() == [
            "-full64",
            "-o",
            "simv",
            "-file",
            "vcs.f",
            "-parameters",
            "parameters.txt",
            str(tmp_path / "before.v"),
            str(tmp_path / "bench.sv"),
        ]
        if mode == "elab":
            assert not (first / "run-args").exists()
        else:
            flags = ["-gui"] if mode == "gui" else []
            assert (first / "run-args").read_text().splitlines() == [
                *flags,
                "+seed=42",
                "+label=one $two",
            ]
        assert not (Path(paths[1]) / "build-args").exists()
        (first / "build-args").unlink()
        if mode == "elab":
            _cli(catalog, tmp_path, "vcs", "gui", "first", "-t", "smoke", "--run-only")
            assert (first / "run-args").read_text().splitlines()[0] == "-gui"
            assert not (first / "build-args").exists()


def _check_vcs_project(folder: Path, root: Path, top: str, mode: str) -> None:
    edam = json.loads((folder / "edam.json").read_text())
    assert edam["toplevel"] == top
    assert edam["flow_options"]["tool"] == "vcs"
    assert edam["flow_options"]["2_stage_flow"] is True
    assert (folder / "vcs.f").read_text().split() == [
        "-top",
        top,
        "-sverilog",
        f"+incdir+{root}/inc",
        "+define+FAST",
        "+define+WIDTH=8",
        "-v",
        str(root / "cells.v"),
        "-y",
        str(root / "models"),
        *(["-debug_access+all"] if mode != "sim" else []),
        "-timescale=1ns/1ps",
    ]


@pytest.mark.parametrize(
    "options",
    [
        {"args": ["-access", "+rwc"]},
        {"run_options": "text"},
        {"run_options": ["+first\n+second"]},
        {"single_unit": "true"},
    ],
)
@pytest.mark.parametrize("tool", list(Simulator))
def test_invalid_simulator_options_report_target(
    tmp_path: Path, options: dict[str, object], tool: Simulator
) -> None:
    from vectra._internal.rtl.model import SourceList

    sources = SourceList((tmp_path / "bench.sv",), "smoke", tools={tool.key: options})
    with pytest.raises(InvalidPackage, match=rf"targets\.smoke\.tools\.{tool.key}"):
        run_simulation(sources, "bench", tmp_path, tool=tool, setup_only=True)
    assert not (tmp_path / "Makefile").exists()


@pytest.mark.parametrize("tool", [Simulator.XCELIUM, Simulator.VCS])
def test_elaboration_failure_stops_simulation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: Simulator
) -> None:
    from vectra._internal.rtl.model import SourceList

    rtl = tmp_path / "bench.v"
    rtl.touch()
    executable = tmp_path / ("vcs" if tool is Simulator.VCS else "xrun")
    executable.write_text('#!/bin/sh\necho "$1" >> calls\nexit 1\n')
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    stamp = tmp_path / ".vectra-elab"
    stamp.touch()  # A failed rebuild must invalidate the previous snapshot.
    with pytest.raises(InvalidPackage, match=f"{tool.label} sim failed for bench"):
        run_simulation(SourceList((rtl,), "sim"), "bench", tmp_path, tool=tool, setup_only=False)
    assert not stamp.exists()
    make = shutil.which("make")
    assert make
    reuse = subprocess.run(  # noqa: S603 - Execute the generated fixture project.
        [make, "sim-only"], cwd=tmp_path, check=False, capture_output=True
    )
    assert reuse.returncode != 0 and b".vectra-elab" in reuse.stderr
    if tool is Simulator.VCS:
        assert (tmp_path / "calls").read_text().splitlines() == ["-full64"]
        assert "-sverilog" in (tmp_path / "vcs.f").read_text().split()
    else:
        assert (tmp_path / "calls").read_text().splitlines() == ["-elaborate"]
        assert "-sv" in (tmp_path / "xrun.f").read_text().splitlines()
    with pytest.raises(InvalidPackage, match="single_unit: true"):
        run_simulation(
            SourceList((rtl,), "sim", tools={tool.key: {"single_unit": False}}),
            "bench",
            tmp_path,
            tool=tool,
            setup_only=True,
        )
