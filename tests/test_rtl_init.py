"""Register the initializer on a flow-owned Typer app."""

from pathlib import Path

import pytest
from typer import Typer
from typer.testing import CliRunner

from vectra._internal.rtl.sources.manifest import SourcesManifest
from vectra.tools.cli import RtlInitContext, add_init_rtl_project_command, add_lock_command


@pytest.fixture
def app() -> Typer:
    cli = Typer()
    add_init_rtl_project_command(cli, name="init-rtl-project")
    add_lock_command(cli)
    return cli


def test_init_rtl_project_keeps_existing_files(app: Typer, tmp_path: Path) -> None:
    root = tmp_path / "My_IP"
    root.mkdir()
    ignore = root / ".gitignore"
    ignore.write_bytes(b"# local\r\n/conanws.yml\r\nwork/")
    runner = CliRunner()
    args = ["init-rtl-project", "--project-dir", str(root)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert 'name = "local.my_ip"' in (root / "conanfile.py").read_text()
    assert 'version = "0.1.0"' in (root / "conanfile.py").read_text()
    assert ignore.read_bytes().startswith(b"# local\r\n/conanws.yml\r\nwork/\r\nconanws.py\r\n")
    assert ignore.read_text().count("conanws.yml") == 1
    assert ".vectra/" in ignore.read_text()
    assert "conan.lock" not in ignore.read_text()
    assert not (root / "vectra.yaml").exists()
    manifest = SourcesManifest.load(root)
    assert manifest.select().name == "synth"
    assert manifest.model_fields_set == {"filesets", "targets"}
    assert manifest.single_unit and manifest.sort_packages
    assert manifest.tool_cwd == Path(".")
    assert not manifest.auto_incdirs
    for name in ("conanfile.py", "sources.yaml"):
        (root / name).write_text("# custom\n")
    before = {path: path.read_bytes() for path in root.iterdir()}
    again = runner.invoke(app, [*args, "demo.other"])
    assert again.exit_code == 0, again.output
    assert {path: path.read_bytes() for path in root.iterdir()} == before


@pytest.mark.parametrize("args", [["bad"], ["demo.cpu.be.gds"], ["demo.cpu", "--version", "[>1]"]])
def test_init_rtl_project_invalid_ref(app: Typer, tmp_path: Path, args: list[str]) -> None:
    root = tmp_path / "new"
    result = CliRunner().invoke(app, ["init-rtl-project", "--project-dir", str(root), *args])
    assert result.exit_code == 1
    assert "namespace.component" in result.stderr
    assert not root.exists()


def test_init_rtl_project_refuses_linked_ignore(app: Typer, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    (tmp_path / ".gitignore").symlink_to(outside)
    result = CliRunner().invoke(app, ["init-rtl-project", "--project-dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "symbolic link" in result.stderr
    assert not outside.exists()


def test_flow_customizes_new_files_and_preserves_edits(tmp_path: Path) -> None:
    calls: list[RtlInitContext] = []

    def customize(project: RtlInitContext) -> None:
        calls.append(project)
        root = project.project_dir
        assert "conanws.yml" in (root / ".gitignore").read_text()
        (root / "scripts").mkdir(exist_ok=True)
        config = root / "conanfile.py"
        if config in project.created_files:
            with config.open("a") as stream:
                stream.write("# flow: demo\n")

    cli = Typer()
    add_init_rtl_project_command(cli, name="new-ip", post_init=customize)
    add_lock_command(cli)
    runner = CliRunner()
    root = (tmp_path / "My_IP").resolve()
    args = ["new-ip", "--project-dir", str(root)]
    result = runner.invoke(cli, [*args, "demo.ip", "--version", "1.2.0"])
    assert result.exit_code == 0, result.output
    assert (root / "scripts").is_dir()
    config = root / "conanfile.py"
    assert config.read_text().endswith("# flow: demo\n")
    files = frozenset(root / name for name in ("conanfile.py", "sources.yaml", ".gitignore"))
    assert calls == [RtlInitContext(root, "demo.ip", "1.2.0", files)]

    config.write_text("# flow: custom\n")
    (root / "sources.yaml").unlink()
    again = runner.invoke(cli, args)
    assert again.exit_code == 0, again.output
    assert config.read_text() == "# flow: custom\n"
    assert len(calls) == 2
    assert calls[1] == RtlInitContext(
        root, "local.my_ip", "0.1.0", frozenset({root / "sources.yaml"})
    )


def test_flow_can_extend_an_already_initialized_project(tmp_path: Path) -> None:
    cli = Typer()
    calls: list[RtlInitContext] = []
    add_init_rtl_project_command(cli, post_init=calls.append)
    add_lock_command(cli)
    runner = CliRunner()
    args = ["init", "demo.cpu", "--project-dir", str(tmp_path)]
    assert runner.invoke(cli, args).exit_code == 0
    assert runner.invoke(cli, args).exit_code == 0
    assert len(calls) == 2
    assert not calls[1].created_files


def test_flow_hook_runs_only_after_success_and_can_fail(tmp_path: Path) -> None:
    def fail(project: RtlInitContext) -> None:
        raise ValueError(f"Missing flow settings for {project.package}")

    cli = Typer()
    add_init_rtl_project_command(cli, post_init=fail)
    add_lock_command(cli)
    runner = CliRunner()
    args = ["init", "--project-dir", str(tmp_path)]
    invalid = runner.invoke(cli, [*args, "bad"])
    assert invalid.exit_code == 1
    assert "Missing flow settings" not in invalid.stderr
    result = runner.invoke(cli, [*args, "demo.cpu"])
    assert result.exit_code == 1
    assert "Missing flow settings for demo.cpu" in result.stderr
    assert "Next, review" not in result.output
    assert (tmp_path / "conanfile.py").is_file()
