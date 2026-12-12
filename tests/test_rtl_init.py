"""Register the initializer on a flow-owned Typer app."""

from pathlib import Path

import pytest
from typer import Typer
from typer.testing import CliRunner

from vectra.tools.cli import add_init_rtl_project_command, add_lock_command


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
    assert "conan.lock" not in ignore.read_text()
    for name in ("conanfile.py", "sources.yaml", "vectra.yaml"):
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
