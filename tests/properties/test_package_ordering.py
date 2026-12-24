"""Generate SystemVerilog imports independently of the ordering implementation."""

from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given
from hypothesis import strategies as st

from tests.fixture_git import write_files
from vectra._internal.rtl.model import SourceLayout, SourceList, SourceOrderBlock
from vectra._internal.rtl.ordering import sort_packages


@st.composite
def _acyclic_imports(draw: st.DrawFn) -> list[set[int]]:
    # A package may depend on any lower index, regardless of file order.
    size = draw(st.integers(1, 8))
    imports: list[set[int]] = [set()]
    for index in range(1, size):
        earlier = st.integers(0, index - 1)
        imports.append(draw(st.sets(earlier)))
    return imports


def _write_packages(root: Path, imports: list[set[int]]) -> list[Path]:
    files = {}
    for index, parents in enumerate(imports):
        names = ", ".join(f"p{parent}::*" for parent in sorted(parents))
        statement = f"import {names};" if names else ""
        suffix = "svh" if index % 2 else "sv"
        files[f"p{index}.{suffix}"] = f"package p{index}; {statement} endpackage\n"
    return list(write_files(root, files).values())


@given(imports=_acyclic_imports(), data=st.data())
def test_packages_precede_consumers_within_their_fileset(
    imports: list[set[int]], data: st.DataObject
) -> None:
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        packages = _write_packages(root, imports)
        modules = write_files(root, {"a.sv": "module a; endmodule", "b.sv": "module b; endmodule"})
        group = tuple(data.draw(st.permutations([*modules.values(), *packages])))
        prelude = root / "defs.svh"
        prelude.write_text("`define WIDTH 4\n")
        layout = SourceLayout(groups=(SourceOrderBlock((prelude,)), SourceOrderBlock(group)))
        inputs = SourceList((prelude, *group), "synth", _layout=layout)
        ordered = sort_packages(inputs)
        assert ordered.files == (
            prelude,
            *ordered.package_files,
            *(p for p in group if p in modules.values()),
        )
        assert sorted(ordered.package_files) == sorted(packages)
        positions = [ordered.files.index(path) for path in packages]
        for consumer, providers in enumerate(imports):
            assert all(positions[provider] < positions[consumer] for provider in providers)
        assert sort_packages(ordered) == ordered


@given(size=st.integers(2, 8), data=st.data())
def test_cycle_keeps_declared_order(size: int, data: st.DataObject) -> None:
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        packages = _write_packages(root, [{(i + 1) % size} for i in range(size)])
        module = root / "top.sv"
        module.write_text("module top; endmodule\n")
        files = (module, *data.draw(st.permutations(packages)))
        assert sort_packages(SourceList(files, "sim")).files == files
