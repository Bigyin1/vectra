"""Exercise the local single-unit corpus without external HDL tools."""

from dataclasses import replace
from pathlib import Path

import pytest

from tests.rtl_corpus.projects import resolve
from vectra.api.rtl import SourceOrderBlock
from vectra.api.single_unit import narrow_single_unit, sort_packages, validate_single_unit


@pytest.fixture(autouse=True)
def require_pyslang() -> None:
    pytest.importorskip("pyslang")


def _models(paths: tuple[Path, ...]) -> set[str]:
    return {path.stem for path in paths if path.parent.name in {"lanes", "spares"}}


def _expected_lanes(kind: str) -> set[str]:
    return {f"{kind}_lane_{bank}_{lane}" for bank in range(4) for lane in range(12)}


@pytest.mark.parametrize(("target", "selected"), [("synth", "base"), ("fast", "fast")])
def test_order_and_narrow_fabric(tmp_path: Path, target: str, selected: str) -> None:
    sources = resolve(tmp_path, "fabric", target)
    assert len(sources.files) == 119
    assert sources.files[0].name == "a_fabric_top.sv"
    assert tuple(path.name for path in sources.package_files) == ("y_words.sv", "z_config.sv")

    ordered = sort_packages(sources)
    report = validate_single_unit(ordered)
    narrowed = narrow_single_unit(ordered)

    assert tuple(path.name for path in ordered.files[:3]) == (
        "z_config.sv",
        "y_words.sv",
        "a_fabric_top.sv",
    )
    assert report.diagnostics == ()
    assert _models(report.unused_files) == _models(sources.files) - _expected_lanes(selected)
    assert len(narrowed.files) == 55
    assert _models(narrowed.files) == _expected_lanes(selected)
    assert narrowed.package_files == ordered.package_files
    assert not validate_single_unit(narrowed).diagnostics


@pytest.mark.parametrize("target", ["synth", "sim", "filtered"])
def test_order_preserves_library_priority_and_model_selection(tmp_path: Path, target: str) -> None:
    inputs = resolve(tmp_path, "library", target)
    if target == "filtered":
        ordered = sort_packages(inputs)
        assert "unknown module 'delay_model'" in validate_single_unit(ordered).diagnostics[0]
        return

    ordered = sort_packages(inputs)
    assert ordered.vlibs == inputs.vlibs
    assert inputs.vlibs[0] not in ordered.incdirs
    assert tuple(path.name for path in ordered.files[:2]) == ("width.sv", "top.sv")
    assert sort_packages(ordered) == ordered
    narrowed = narrow_single_unit(ordered)
    assert [path.name for path in narrowed.vlibs] == ["cells"]
    assert ("delay_model.sv" in {path.name for path in narrowed.files}) == (target == "sim")
    assert not validate_single_unit(narrowed).diagnostics


@pytest.mark.parametrize("name", ["scoped-port", "shared-header"])
def test_explicit_order_compiles(tmp_path: Path, name: str) -> None:
    inputs = resolve(tmp_path, name, "explicit")
    assert sort_packages(inputs) == inputs
    assert not validate_single_unit(inputs).diagnostics


def test_shared_guarded_header_has_one_definition(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "shared-header")
    assert not validate_single_unit(inputs).diagnostics
    assert sort_packages(inputs) == inputs


@pytest.mark.parametrize("target", ["synth", "included"])
def test_package_precedes_scoped_port_type(tmp_path: Path, target: str) -> None:
    inputs = resolve(tmp_path, "scoped-port", target)
    ordered = sort_packages(inputs)
    assert [path.name for path in ordered.files] == ["types_pkg.sv", "top.sv"]


def test_package_sort_handles_transitive_imports_and_is_idempotent(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "package-chain")
    ordered = sort_packages(inputs)
    assert ordered.files == tuple(reversed(inputs.files))
    assert ordered.package_files == ordered.files[:-1]
    assert sort_packages(ordered) == ordered


def test_package_sort_preserves_libraries_and_omissions(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "library")
    manual = inputs
    assert len(manual.vlibs) == 2
    assert sort_packages(manual) == manual
    selected = sort_packages(replace(manual, _omitted_filesets=()))
    assert "delay_model" in validate_single_unit(selected).diagnostics[0]


def test_package_sort_does_not_repair_a_missing_macro(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "library")
    inputs = replace(inputs, files=tuple(reversed(inputs.files)))
    ordered = sort_packages(inputs)
    assert any("WIDTH" in item for item in validate_single_unit(ordered).diagnostics)


def test_sort_returns_the_package_order_despite_a_missing_macro(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "unit-import", "called")
    top, imports, package, child = inputs.files
    ordered = sort_packages(inputs)
    assert ordered.files == (top, package, imports, child)
    assert "SIZE" in validate_single_unit(ordered).diagnostics[0]


def test_package_sort_respects_component_boundaries(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "package-chain", size=3)
    top, p0, p1, p2 = inputs.files
    blocks = (
        SourceOrderBlock((p1, p2)),
        SourceOrderBlock((top, p0)),
    )
    mixed = replace(inputs, files=(p1, p2, top, p0), _order=blocks)
    assert sort_packages(mixed).files == (p2, p1, p0, top)

    invalid = replace(
        inputs,
        _order=(
            SourceOrderBlock((top, p0)),
            SourceOrderBlock((p1, p2)),
        ),
    )
    # Even an incorrect split must keep both groups in the declared order.
    assert sort_packages(invalid).files == (p0, top, p2, p1)


def test_selected_testbench_header_supplies_macro(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "selection", "sim")
    assert [path.name for path in sort_packages(inputs).files] == ["overrides.svh", "top.sv"]


@pytest.mark.parametrize("target", ["restricted", "synth"])
def test_unavailable_testbench_header_cannot_supply_macro(tmp_path: Path, target: str) -> None:
    inputs = resolve(tmp_path, "selection", target)
    ordered = sort_packages(inputs)
    assert any("BUS_WIDTH" in item for item in validate_single_unit(ordered).diagnostics)


@pytest.mark.parametrize("target", ["local", "unit"])
def test_visible_import_allows_unqualified_port_type(tmp_path: Path, target: str) -> None:
    inputs = resolve(tmp_path, "scoped-port", target)
    assert sort_packages(inputs) == inputs
    assert not validate_single_unit(inputs).diagnostics


@pytest.mark.parametrize("target", ["bare", "other"])
def test_single_unit_does_not_import_package_members_implicitly(
    tmp_path: Path, target: str
) -> None:
    inputs = resolve(tmp_path, "scoped-port", target)
    ordered = sort_packages(inputs)
    assert any(
        "undeclared identifier 'word_t'" in item
        for item in validate_single_unit(ordered).diagnostics
    )


def test_inactive_package_name_and_class_scope_do_not_constrain_order(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "scoped-port", "inactive")
    ordered = sort_packages(inputs)
    assert [p.name for p in ordered.files] == ["types_pkg.sv", "inactive.sv"]
    assert not validate_single_unit(ordered).diagnostics


def test_sparse_pipeline_keeps_symlink_paths_and_macro_precedence(tmp_path: Path) -> None:
    from vectra.api.rtl import SourceOrderBlock

    inputs = resolve(tmp_path, "soft-unit", "typed", size=8)
    directory = tmp_path / "links"
    directory.mkdir()
    for path in inputs.files:
        (directory / path.name).symlink_to(path)
    alias = tmp_path / "alias"
    alias.symlink_to(directory, target_is_directory=True)
    links = tuple(alias / path.name for path in inputs.files)
    linked = replace(
        inputs,
        files=links,
        package_files=(alias / "word_pkg.sv",),
        _order=(SourceOrderBlock(links[:1]), SourceOrderBlock(links[1:])),
    )
    ordered = sort_packages(linked)
    assert ordered.files[0] == alias / "reset.svh"
    assert set(ordered.files) == set(links)
    assert ordered.files.index(alias / "word_pkg.sv") < ordered.files.index(alias / "typed_top.sv")
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize("target", ["conflict", "unused"])
def test_validation_reports_active_duplicate_definitions_after_narrowing(
    tmp_path: Path, target: str
) -> None:
    inputs = resolve(tmp_path, "duplicate-definitions", target)
    report = validate_single_unit(inputs)
    assert report.unused_files == report.unused_vlibs == ()
    assert len(report.diagnostics) == 2
    for name in ("types_pkg", "leaf"):
        diagnostic = next(
            item for item in report.diagnostics if f"duplicate definition of '{name}'" in item
        )
        assert "error:" in diagnostic
        assert "first.sv:" in diagnostic
        assert "second.sv:" in diagnostic
    for operation in (sort_packages, narrow_single_unit):
        assert validate_single_unit(operation(inputs)).diagnostics == report.diagnostics


def test_inactive_duplicate_definitions_are_ignored(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "duplicate-definitions")
    assert not validate_single_unit(inputs).diagnostics
    ordered = sort_packages(inputs)
    assert ordered.files == inputs.files
    assert ordered.package_files == inputs.files[:1]
    assert not validate_single_unit(narrow_single_unit(ordered)).diagnostics
