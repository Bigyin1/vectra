"""Check which paths implicit RTL source discovery can select."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from tests.fixture_git import git_repository, write_files
from vectra._internal.rtl.manifest import FileSet, SourcePaths, resolve_fileset
from vectra.api.errors import InvalidPackage


def test_exclusions_run_before_hdl_symlink_validation(tmp_path: Path) -> None:
    root = tmp_path / "project"
    outside = tmp_path / "outside.sv"
    outside.touch()
    write_files(root, {"top.sv": "", ".venv/bin/placeholder": ""})
    (root / ".venv/bin/outside.sv").symlink_to(outside)
    (root / "non-hdl").symlink_to(outside)
    paths = SourcePaths(root, {})

    sources = resolve_fileset(paths, FileSet(add=["."], exclude=[".venv"]), ())
    assert sources.files == (root / "top.sv",)

    with pytest.raises(InvalidPackage, match="Source path escapes the source tree"):
        resolve_fileset(paths, FileSet(add=["."]), ())


def test_implicit_search_applies_gitignore_but_preserves_tracked_files(tmp_path: Path) -> None:
    root = git_repository(tmp_path / "checkout", {"rtl/build/tracked.sv": ""})
    write_files(
        root,
        {
            ".gitignore": "build/\n*.sv\n!top.sv\n",
            "rtl/.gitignore": "!keep.sv\nheaders/\n",
            "rtl/top.sv": "",
            "rtl/keep.sv": "",
            "rtl/drop.sv": "",
            "rtl/build/drop.sv": "",
            "rtl/headers/drop.svh": "",
        },
    )
    directory = root / "rtl"
    paths = SourcePaths(directory, {})
    expected = (directory / "build/tracked.sv", directory / "keep.sv", directory / "top.sv")
    for add in [["."], ["**/*.sv"]]:
        sources = resolve_fileset(paths, FileSet(add=add), ())
        assert sources.files == expected
        assert sources.incdirs == ()


def test_explicit_ignored_file_only_yields_to_manifest_exclusions(tmp_path: Path) -> None:
    root = git_repository(tmp_path / "checkout", {".gitignore": "generated/\n"})
    path = write_files(root, {"generated/top.sv": ""})["generated/top.sv"]
    paths = SourcePaths(root, {})
    with patch("vectra._internal.rtl.gitignore.run") as git:
        sources = resolve_fileset(paths, FileSet(add=["generated/top.sv"]), ())
        assert sources.files == (path,)
        excluded = resolve_fileset(
            paths, FileSet(add=["generated/top.sv"], exclude=["generated"]), ()
        )
        assert excluded.files == ()
        git.assert_not_called()
    ignored = resolve_fileset(paths, FileSet(add=["generated/*.sv"]), ())
    assert ignored.files == ()


def test_ignored_ancestor_does_not_prevent_scanning_a_component(tmp_path: Path) -> None:
    checkout = git_repository(tmp_path / "checkout", {".gitignore": "local-cache/\n"})
    root = checkout / "local-cache/project/rtl"
    write_files(root, {"top.sv": ""})
    sources = resolve_fileset(SourcePaths(root, {}), FileSet(add=["."]), ())
    assert sources.files == (root / "top.sv",)


def test_unmatched_add_glob_names_the_manifest_and_fileset(tmp_path: Path) -> None:
    paths = SourcePaths(tmp_path, {})
    with pytest.raises(InvalidPackage) as error:
        resolve_fileset(paths, FileSet(add=["wrong/*.sv"]), (), name="board")
    assert "'wrong/*.sv'" in str(error.value)
    assert "File Set 'board'" in str(error.value)
    assert str(tmp_path / "sources.yaml") in str(error.value)

    sources = resolve_fileset(paths, FileSet(exclude=["wrong/*.sv"]), (), name="board")
    assert sources.files == ()
