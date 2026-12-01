"""Exercise the separate stage CLI with Git sources and a real local registry."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path

import pytest
from typer import Typer
from typer.testing import CliRunner

from coreref.api.catalog import Catalog
from coreref.api.query import SearchQuery
from coreref.api.records import Ref
from coreref.api.rtl import macro_artifacts, source_list
from coreref.testing import LocalServer, Sandbox
from coreref.tools.manifest import ManifestFile

_EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "stub-flow"


@pytest.fixture
def stub_cli(monkeypatch: pytest.MonkeyPatch) -> Typer:
    monkeypatch.syspath_prepend(str(_EXAMPLE / "src"))
    app = import_module("coreref_stub_flow.cli").app
    assert isinstance(app, Typer)
    return app


def _call(app: Typer, home: Path, command: str, manifest: Path, *flags: str) -> dict[str, object]:
    args = ["--conan-home", str(home), command, str(manifest), *flags]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, (result.output, result.exception)
    data = json.loads(result.stdout)
    assert isinstance(data, dict)
    return data


def _publish_route(app: Typer, server: LocalServer, sandbox: Sandbox) -> dict[str, Ref]:
    publications = {}
    route = (
        ("rtl", "stdlib/rtl/dependencies.yaml"),
        ("rtl", "cpu/rtl/dependencies.yaml"),
        ("rtl", "soc/rtl/dependencies.yaml"),
        ("dft-rtl", "cpu/dft/dft-rtl.yaml"),
        ("synth", "cpu/backend/synth.yaml"),
        ("scan-tcl", "cpu/dft/scan-tcl.yaml"),
        ("route", "cpu/backend/route.yaml"),
        ("dft-sim", "cpu/dft/dft-sim.yaml"),
    )
    for index, (command, path) in enumerate(route):
        home = server.configure(sandbox.root / f"stage-{index}")
        result = _call(app, home, command, sandbox.projects / path)
        coordinates = result["ref"]
        assert isinstance(coordinates, dict)
        ref = Ref.from_fields(**coordinates)
        assert ref.version == "1.0" and ref.revision
        key = ref.component if command == "rtl" else command
        publications[key] = ref
    return publications


def _check_lint(app: Typer, home: Path, projects: Path, synth: Ref) -> None:
    reader = Catalog(home)
    rtl_manifest = projects / "soc/rtl/dependencies.yaml"
    before_lint = reader.search_refs(SearchQuery(), all_revisions=True)
    assert _call(app, home, "lint", rtl_manifest)["sources"] == ["util.sv", "cpu.sv", "soc.sv"]
    physical = _call(app, home, "lint", rtl_manifest, "--physical")
    assert physical["sources"] == ["util.sv", "soc.sv"]
    macro_files = physical["macro_files"]
    assert isinstance(macro_files, list)
    assert set(macro_files) == {"cpu.lef", "cpu.lib"}
    synth_lint = _call(app, home, "lint", projects / "cpu/backend/synth.yaml")
    synth_receipt = json.loads(reader.get(synth).files["netlist.v"].read_text())
    assert synth_lint["upstream"] == synth_receipt["upstream"]
    assert synth_receipt["upstream"]["dft-rtl"]["files"]["dft.sv"]
    assert reader.search_refs(SearchQuery(), all_revisions=True) == before_lint


def _check_gds_and_sim(reader: Catalog, refs: dict[str, Ref]) -> None:
    soc = reader.info(refs["soc"])
    assert soc.payload == {
        "stage": "rtl",
        "rtl": {"kind": "hard-macro", "top": "soc", "targets": ("SYN",)},
    }
    sources = source_list(reader, soc.ref, exclude_macros=True)
    assert tuple(path.name for path in sources.files) == ("util.sv", "soc.sv")
    (route,) = macro_artifacts(reader, sources, "lib-lef")
    assert route.ref == refs["route"]
    receipt = json.loads(route.files["cpu.gds"].read_text())
    assert receipt["rtl_anchor"] == str(refs["cpu"])
    assert receipt["upstream"]["synth"]["ref"] == str(refs["synth"])
    assert receipt["upstream"]["scan-tcl"]["ref"] == str(refs["scan-tcl"])
    sim = reader.get(refs["dft-sim"])
    assert json.loads(sim.files["vectors.json"].read_text())["rtl_anchor"] == str(refs["cpu"])


@pytest.mark.conan_remote
def test_stub_route_commands_and_lint_reuse_stage_manifests(
    stub_cli: Typer, conan_server: LocalServer, tmp_path: Path
) -> None:
    sandbox = Sandbox(conan_server, tmp_path / "sandbox")
    projects = sandbox.load_projects(
        _EXAMPLE / "projects",
        repositories=("stdlib/rtl", "cpu/rtl", "cpu/dft", "cpu/backend", "soc/rtl"),
    )
    refs = _publish_route(stub_cli, conan_server, sandbox)
    _check_lint(stub_cli, conan_server.configure(tmp_path / "lint"), projects, refs["synth"])
    reader = Catalog(conan_server.configure(tmp_path / "consumer"))
    _check_gds_and_sim(reader, refs)


def test_stage_command_validates_the_manifest_stage(stub_cli: Typer) -> None:
    manifest = _EXAMPLE / "projects" / "cpu" / "backend" / "synth.yaml"
    result = CliRunner().invoke(stub_cli, ["scan-tcl", str(manifest)])
    assert result.exit_code == 1
    assert "Expected stage 'scan-tcl', got 'synth'" in result.stderr


def test_rtl_manifest_preserves_declared_stage_on_save(tmp_path: Path) -> None:
    path = tmp_path / "dependencies.yaml"
    path.write_text("ref: demo.cpu/1.0\nstage: rtl\n")
    ManifestFile(path).save()
    assert ManifestFile(path).stage == "rtl"
