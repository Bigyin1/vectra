"""Check which paths implicit RTL source discovery can select."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from tests.fixture_git import git_repository, write_files
from vectra._internal.errors import InvalidPackage
from vectra._internal.rtl.discovery import local_manifest
from vectra._internal.rtl.sources.fileset import FileSet, resolve_fileset
from vectra._internal.rtl.sources.paths import SourcePaths


def test_exclusions_run_before_hdl_symlink_validation(tmp_path: Path) -> None:
    root = tmp_path / "project"
    outside = tmp_path / "outside.sv"
    outside.touch()
    write_files(root, {"top.sv": "", ".venv/bin/placeholder": ""})
    (root / ".venv/bin/outside.sv").symlink_to(outside)
    (root / "non-hdl").symlink_to(outside)
    paths = SourcePaths(root, {})

    sources = resolve_fileset(paths, FileSet(files=["."], exclude=[".venv"]), ())
    assert sources.files == (root / "top.sv",)

    with pytest.raises(InvalidPackage, match="Source path escapes the source tree"):
        resolve_fileset(paths, FileSet(files=["."]), ())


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
    for entries in [["."], ["**/*.sv"]]:
        sources = resolve_fileset(paths, FileSet(files=[*entries]), ())
        assert sources.files == expected
        assert sources.incdirs == ()


def test_explicit_ignored_file_only_yields_to_manifest_exclusions(tmp_path: Path) -> None:
    root = git_repository(tmp_path / "checkout", {".gitignore": "generated/\n"})
    path = write_files(root, {"generated/top.sv": ""})["generated/top.sv"]
    paths = SourcePaths(root, {})
    with patch("vectra._internal.rtl.sources.gitignore.run") as git:
        sources = resolve_fileset(paths, FileSet(files=["generated/top.sv"]), ())
        assert sources.files == (path,)
        excluded = resolve_fileset(
            paths, FileSet(files=["generated/top.sv"], exclude=["generated"]), ()
        )
        assert excluded.files == ()
        git.assert_not_called()
    ignored = resolve_fileset(paths, FileSet(files=["generated/*.sv"]), ())
    assert ignored.files == ()


def test_ignored_ancestor_does_not_prevent_scanning_a_component(tmp_path: Path) -> None:
    checkout = git_repository(tmp_path / "checkout", {".gitignore": "local-cache/\n"})
    root = checkout / "local-cache/project/rtl"
    write_files(root, {"top.sv": ""})
    sources = resolve_fileset(SourcePaths(root, {}), FileSet(files=["."]), ())
    assert sources.files == (root / "top.sv",)


def test_unmatched_source_glob_names_the_manifest_and_fileset(tmp_path: Path) -> None:
    paths = SourcePaths(tmp_path, {})
    with pytest.raises(InvalidPackage) as error:
        resolve_fileset(paths, FileSet(files=["wrong/*.sv"]), (), name="board")
    assert "'wrong/*.sv'" in str(error.value)
    assert "File Set 'board'" in str(error.value)
    assert str(tmp_path / "sources.yaml") in str(error.value)

    sources = resolve_fileset(paths, FileSet(exclude=["wrong/*.sv"]), (), name="board")
    assert sources.files == ()


def test_overlapping_globs_resolve_each_candidate_once(tmp_path: Path) -> None:
    files = ("a.sv", "rtl/deep/b.sv", "rtl/deep/defs.svh")
    write_files(tmp_path, dict.fromkeys(files, ""))
    paths = SourcePaths(tmp_path, {})
    fileset = FileSet(files=["a.sv", "rtl/**/*", "rtl", "**/*.sv"])
    with patch.object(Path, "resolve", autospec=True, side_effect=Path.resolve) as resolve:
        selected = resolve_fileset(paths, fileset, ())
    assert selected.files == tuple(tmp_path / name for name in files)
    assert resolve.call_count == len(files)


def test_blackbox_reuses_selected_glob(tmp_path: Path) -> None:

    write_files(tmp_path, {"models/a.v": "", "models/b.v": ""})
    models = FileSet(blackbox=True, files=["models/*.v"], exclude=["models/b.v"])
    paths = SourcePaths(tmp_path, {})
    with patch.object(Path, "glob", autospec=True, side_effect=Path.glob) as glob:
        selected = resolve_fileset(paths, models, ())
        assert resolve_fileset(paths, models, ()) == selected
    assert selected.files == (tmp_path / "models/a.v",)
    assert glob.call_count == 1


def test_exclude_never_expands_a_glob_on_disk(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    shared = tmp_path / "models"
    write_files(root, {"rtl/top.sv": "", "rtl/debug.sv": "", "other/debug.sv": ""})
    write_files(shared, {"fast/ram.v": "", "slow/ram.v": ""})
    paths = SourcePaths(root, {"MODELS": str(shared)})
    fileset = FileSet(
        files=["rtl/top.sv", "rtl/debug.sv"],
        vlibs=["${MODELS}/slow/ram.v", "${MODELS}/fast/ram.v"],
        exclude=["**/debug.sv", "${MODELS}/**/slow/*.v", "/unrelated/**/*.sv"],
    )
    with patch.object(Path, "glob", side_effect=AssertionError("unexpected glob scan")):
        selected = resolve_fileset(paths, fileset, ())
    assert selected.files == (root / "rtl/top.sv",)
    assert selected.vlibs == (shared / "fast/ram.v",)
    assert selected.excluded_files == (root / "rtl/debug.sv", shared / "slow/ram.v")


def test_exclude_patterns_are_anchored_and_match_directory_components(tmp_path: Path) -> None:
    files = ("a.sv", "rtl/a.sv", "rtl/b.sv", "rtl/nested/a.sv", "rtl/nested/tmp1/x.v", "tmp2/y.v")
    write_files(tmp_path, dict.fromkeys(files, ""))
    paths = SourcePaths(tmp_path, {})
    fileset = FileSet(files=["."], exclude=["*.sv", "rtl/?.sv", "**/tmp[12]"])
    selected = resolve_fileset(paths, fileset, ())
    assert selected.files == (tmp_path / "rtl/nested/a.sv",)
    assert set(selected.excluded_files) == {tmp_path / f for f in files} - set(selected.files)


def test_selected_exclude_rejects_an_unavailable_installation(tmp_path: Path) -> None:
    write_files(tmp_path, {"a.sv": "", "b.sv": ""})
    paths = SourcePaths(tmp_path, {})
    fileset = FileSet(files=["."], exclude=["${VECTRA_TEST_UNSET}/**/*.sv", "**/a.sv"])
    with pytest.raises(InvalidPackage, match="VECTRA_TEST_UNSET"):
        resolve_fileset(paths, fileset, ())


def test_recursive_exclude_matches_library_directory_without_enumerating_cells(
    tmp_path: Path,
) -> None:
    write_files(tmp_path, {"vendor/cell.v": "", "other/cell.v": ""})
    fileset = FileSet(vlibs=["vendor", "other"], exclude=["vendor/**", "other/*.v"])
    with patch.object(Path, "glob", side_effect=AssertionError("unexpected glob scan")):
        selected = resolve_fileset(SourcePaths(tmp_path, {}), fileset, ())
    assert selected.vlibs == (tmp_path / "other",)
    assert not selected.excluded_files


def test_package_paths_are_scoped_to_the_current_artifacts(tmp_path: Path) -> None:
    root = tmp_path / "checkout"
    root.mkdir()
    outputs = tmp_path / "package[1]"
    write_files(outputs, {"gen/core.sv": "", "gen/debug.sv": "", "lib/cell.v": ""})
    paths = SourcePaths(root, {"PACKAGE_ROOT": str(root)}, outputs)
    sources = resolve_fileset(
        paths,
        FileSet(
            files=["${PACKAGE_ROOT}/gen"],
            exclude=["${PACKAGE_ROOT}/gen/debug.sv"],
            vlibs=["${PACKAGE_ROOT}/lib/*.v"],
        ),
        (),
    )
    assert sources.files == (outputs / "gen/core.sv",)
    assert sources.vlibs == (outputs / "lib/cell.v",)
    with pytest.raises(InvalidPackage, match="package-relative"):
        resolve_fileset(paths, FileSet(files=["${PACKAGE_ROOT}/../checkout"]), ())
    (outputs / "escape").symlink_to(root, target_is_directory=True)
    with pytest.raises(InvalidPackage, match="escapes"):
        resolve_fileset(paths, FileSet(incdirs=["${PACKAGE_ROOT}/escape"]), ())


def test_nested_recipe_owns_its_sources_yaml(tmp_path: Path) -> None:
    write_files(tmp_path, {"rtl/sources.yaml": "targets: {export: {}}", "rtl/conanfile.py": ""})
    assert not local_manifest(tmp_path).exists()
    assert local_manifest(tmp_path / "rtl") == tmp_path / "rtl/sources.yaml"
