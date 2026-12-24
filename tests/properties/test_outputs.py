"""Round-trip declared outputs through the same metadata and copy steps as publication."""

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.fixture_git import write_files
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.recipe import StoredRecipe
from vectra._internal.packages.records import Ref
from vectra._internal.publication.inputs import PackageInput, Publication, _prepare
from vectra._internal.publication.outputs import collect_outputs

_names = st.text(alphabet="abc012_-", min_size=1, max_size=8)
_directories = st.lists(_names, min_size=1, max_size=5).map("/".join)


@given(
    folder=_directories,
    files=st.dictionaries(_names, st.binary(max_size=64), min_size=1, max_size=6),
    copy_directory=st.booleans(),
)
def test_publication_preserves_paths_and_bytes(
    folder: str, files: dict[str, bytes], *, copy_directory: bool
) -> None:
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        source = root / "source"
        expected = {f"{folder}/{name}.sv": content for name, content in files.items()}
        write_files(source, {**expected, "local.log": "", "shared.lib": "timing"})
        record = PackageInput(Ref("chip/1.0"), pkg_types=("rtl",))
        outputs = {
            "rtl": {"directory": folder} if copy_directory else f"{folder}/*.sv",
            "timing": {"path": str(source / "shared.lib"), "external": True},
        }
        collect_outputs(record, source, outputs)
        publication = Publication(source / "conanfile.py", _prepare(record), ())
        binary = root / "binary"
        artifacts = binary / "artifacts"
        publication.copy_files(artifacts)
        stored = StoredRecipe(
            root, reference="chip/1.0", conan_data={"vectra": publication.metadata}
        )
        installed = stored.artifact(binary, "test")
        assert {
            p.relative_to(artifacts).as_posix() for p in artifacts.rglob("*") if p.is_file()
        } == set(expected)
        assert {name: installed.files[name].read_bytes() for name in expected} == expected
        assert installed.files["timing/0/shared.lib"] == source / "shared.lib"


@given(folder=_directories, child=_names, reverse=st.booleans())
def test_output_file_cannot_also_be_an_output_directory(
    folder: str, child: str, *, reverse: bool
) -> None:
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        write_files(root, {"a.sv": "", "b.sv": ""})
        destinations = [folder, f"{folder}/{child}.sv"]
        if reverse:
            destinations.reverse()
        outputs = {
            role: {"path": f"{role}.sv", "destination": dest}
            for role, dest in zip(("a", "b"), destinations, strict=True)
        }
        record = PackageInput(Ref("chip/1.0"), pkg_types=("rtl",))
        collect_outputs(record, root, outputs)
        with pytest.raises(InvalidPackage, match="overlap"):
            _prepare(record)
