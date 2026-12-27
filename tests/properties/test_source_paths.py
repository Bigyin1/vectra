"""Check source selection against file names known before expansion."""

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.fixture_git import write_files
from vectra._internal.errors import InvalidPackage
from vectra._internal.rtl.sources.fileset import FileSet, resolve_fileset
from vectra._internal.rtl.sources.paths import SourcePaths

_folders = st.lists(
    st.sampled_from(["rtl", "ip.v2", "bus-0", "regs_42", "unit a"]), min_size=1, max_size=5
).map("/".join)


@given(
    folder=_folders,
    indices=st.sets(st.integers(0, 30), min_size=1, max_size=9),
    pattern=st.sampled_from(["", "/*.sv", "/**/*.sv"]),
    omit=st.sampled_from(["0", "1", "2", "3"]),
)
def test_mixed_rtl_selection_survives_relocation(
    folder: str, indices: set[int], pattern: str, omit: str
) -> None:
    names = sorted(f"reg{i}.sv" for i in indices)
    kept = [name for name in names if not name.startswith("reg" + omit)]
    prefix = f"${{PACKAGE_ROOT}}/{folder}"
    selection = FileSet(
        files=["core.sv", prefix + pattern, f"{prefix}/{names[0]}", prefix + pattern],
        exclude=[f"{prefix}/reg{omit}*.sv"],
        incdirs=[prefix],
    )
    with TemporaryDirectory() as tmp:
        checkout = Path(tmp).resolve() / "project [a]"
        write_files(checkout, {"core.sv": ""})
        for artifacts in (checkout, checkout.parent / "cache [1]"):
            generated = artifacts / folder
            write_files(generated, dict.fromkeys(names, ""))
            paths = SourcePaths(checkout, {}, artifacts)
            selected = resolve_fileset(paths, selection, ())
            assert selected.files == (checkout / "core.sv", *(generated / n for n in kept))
            assert selected.incdirs == (generated,)
            assert set(selected.excluded_files) == {generated / n for n in set(names) - set(kept)}


@given(folder=_folders, field=st.sampled_from(["files", "incdirs", "vlibs", "exclude"]))
def test_package_paths_reject_parent_traversal(folder: str, field: str) -> None:
    paths = SourcePaths(Path("/project"), {"SUBDIR": f"../{folder}"})
    selection = FileSet.model_validate({field: ["${PACKAGE_ROOT}/${SUBDIR}"]})
    with pytest.raises(InvalidPackage, match="package-relative"):
        resolve_fileset(paths, selection, ())
