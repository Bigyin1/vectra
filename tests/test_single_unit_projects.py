"""Exercise the local single-unit corpus without external HDL tools."""

from dataclasses import replace
from pathlib import Path

import pytest

from tests.rtl_corpus.projects import resolve
from vectra.api.errors import InvalidPackage, SingleUnitCheckError
from vectra.api.rtl import SourceOrderBlock
from vectra.api.single_unit import narrow_single_unit, order_single_unit, validate_single_unit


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

    ordered = order_single_unit(sources)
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


@pytest.mark.parametrize("authored", [True, False], ids=("hand-ordered", "ambiguous-glob"))
def test_fabric_prelude_respects_authored_macro_order(tmp_path: Path, *, authored: bool) -> None:
    sources = resolve(tmp_path, "fabric", "explicit" if authored else "ambiguous")

    if not authored:
        assert not validate_single_unit(sources).diagnostics
        with pytest.raises(InvalidPackage, match="Ambiguous single-unit order") as error:
            order_single_unit(sources)
        assert "a_select.svh" in str(error.value)
        return
    assert validate_single_unit(sources).diagnostics

    ordered = order_single_unit(sources)
    paths = [path.name for path in ordered.files]
    assert paths.index("z_enable.svh") < paths.index("a_select.svh")
    assert paths.index("width.svh") < paths.index("z_config.sv")
    assert not validate_single_unit(ordered).diagnostics
    assert _models(narrow_single_unit(ordered).files) == _expected_lanes("fast")


@pytest.mark.parametrize("target", ["typed", "called", "constant", "local", "qualified", "shadow"])
def test_unit_import_before_bound_consumer(tmp_path: Path, target: str) -> None:
    sources = resolve(tmp_path, "unit-import", target)
    top, imports, child, package = sources.files
    assert top.stem == "a_top" and child.stem == "c_child"
    ordered = order_single_unit(sources)
    assert ordered.files.index(child) < ordered.files.index(top)
    if target in {"typed", "called", "constant"}:
        assert ordered.files == (package, imports, child, top)
    else:
        assert ordered.files.index(child) < ordered.files.index(imports)
    assert not validate_single_unit(ordered).diagnostics


def test_order_error_traces_macro_argument_to_its_own_line(tmp_path: Path) -> None:
    sources = resolve(tmp_path, "macro-cycle", "locked")
    with pytest.raises(InvalidPackage, match="Cycle in single-unit order") as error:
        order_single_unit(sources)
    detail = str(error.value)
    assert "consumer.sv:7" in detail
    assert detail.index("`FIELD at") < detail.index("`PKG_TYPE at")
    assert "calls.svh:2" in detail and "calls.svh:1" in detail


def test_multiple_macro_providers_show_nested_call_chain(tmp_path: Path) -> None:
    sources = resolve(tmp_path, "macro-cycle", "conflicts")
    with pytest.raises(InvalidPackage, match="macro MISSING_WIDTH") as error:
        order_single_unit(sources)
    detail = str(error.value)
    assert "consumer.sv:4" in detail
    assert detail.index("`WRAP_WIDTH at") < detail.index("`INNER_WIDTH at")
    assert all(path in detail for path in ("first.svh:1", "second.svh:1", "calls.svh:3"))


def test_cycle_reports_both_edges(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "macro-cycle")
    with pytest.raises(InvalidPackage, match="Cycle in single-unit order") as error:
        order_single_unit(inputs)
    assert all(
        term in str(error.value) for term in ("DATA_WIDTH", "ADDR_WIDTH", "leaf.sv", "top.sv")
    )


@pytest.mark.parametrize("target", ["synth", "sim", "filtered"])
def test_order_preserves_library_priority_and_model_selection(tmp_path: Path, target: str) -> None:
    inputs = resolve(tmp_path, "library", target)
    if target == "filtered":
        with pytest.raises(InvalidPackage, match="unknown module 'delay_model'"):
            order_single_unit(inputs)
        return

    ordered = order_single_unit(inputs)
    assert ordered.vlibs == inputs.vlibs
    assert inputs.vlibs[0] not in ordered.incdirs
    assert tuple(path.name for path in ordered.files[:2]) == ("width.sv", "top.sv")
    assert order_single_unit(ordered) == ordered
    narrowed = narrow_single_unit(ordered)
    assert [path.name for path in narrowed.vlibs] == ["cells"]
    assert ("delay_model.sv" in {path.name for path in narrowed.files}) == (target == "sim")
    assert not validate_single_unit(narrowed).diagnostics


@pytest.mark.parametrize("name", ["scoped-port", "shared-header"])
def test_explicit_order_compiles(tmp_path: Path, name: str) -> None:
    inputs = resolve(tmp_path, name, "explicit")
    assert order_single_unit(inputs) == inputs
    assert not validate_single_unit(inputs).diagnostics


def test_shared_guarded_header_has_one_definition(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "shared-header")
    assert not validate_single_unit(inputs).diagnostics
    assert order_single_unit(inputs) == inputs


@pytest.mark.parametrize("target", ["synth", "included"])
@pytest.mark.parametrize("packages_only", [True, False])
def test_package_precedes_scoped_port_type(
    tmp_path: Path, target: str, *, packages_only: bool
) -> None:
    inputs = resolve(tmp_path, "scoped-port", target)
    ordered = order_single_unit(inputs, packages_only=packages_only)
    assert [path.name for path in ordered.files] == ["types_pkg.sv", "top.sv"]


def test_package_sort_handles_transitive_imports_and_is_idempotent(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "package-chain")
    ordered = order_single_unit(inputs, packages_only=True)
    assert ordered.files == tuple(reversed(inputs.files))
    assert ordered.package_files == ordered.files[:-1]
    assert order_single_unit(ordered, packages_only=True) == ordered


def test_package_sort_preserves_libraries_and_omissions(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "library")
    manual = replace(inputs, files=tuple(reversed(inputs.files)))
    assert len(manual.vlibs) == 2
    assert order_single_unit(manual, packages_only=True) == manual
    with pytest.raises(InvalidPackage, match="delay_model"):
        order_single_unit(replace(manual, _omitted_filesets=()), packages_only=True)


def test_package_sort_does_not_repair_a_missing_macro(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "library")
    with pytest.raises(InvalidPackage, match="WIDTH"):
        order_single_unit(inputs, packages_only=True)


def test_check_error_carries_the_sorted_list_without_repairing_macros(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "unit-import", "called")
    top, imports, child, package = inputs.files
    with pytest.raises(SingleUnitCheckError, match="SIZE") as error:
        order_single_unit(inputs, packages_only=True)
    assert error.value.sources.files == (top, package, imports, child)
    assert "SIZE" in error.value.diagnostics[0]


@pytest.mark.parametrize("packages_only", [True, False])
def test_package_sort_respects_component_boundaries(tmp_path: Path, *, packages_only: bool) -> None:
    inputs = resolve(tmp_path, "package-chain", size=3)
    top, p0, p1, p2 = inputs.files
    blocks = (
        SourceOrderBlock((p1, p2), (), dependency=True),
        SourceOrderBlock((top, p0), ()),
    )
    mixed = replace(inputs, files=(p1, p2, top, p0), _order=blocks)
    assert order_single_unit(mixed, packages_only=packages_only).files == (p2, p1, p0, top)

    invalid = replace(
        inputs,
        _order=(
            SourceOrderBlock((top, p0), (), dependency=True),
            SourceOrderBlock((p1, p2), ()),
        ),
    )
    with pytest.raises(InvalidPackage, match="component boundary"):
        order_single_unit(invalid, packages_only=packages_only)


def test_selected_testbench_header_supplies_macro(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "selection", "sim")
    assert [path.name for path in order_single_unit(inputs).files] == ["overrides.svh", "top.sv"]


@pytest.mark.parametrize("target", ["restricted", "synth"])
def test_unavailable_testbench_header_cannot_supply_macro(tmp_path: Path, target: str) -> None:
    inputs = resolve(tmp_path, "selection", target)
    with pytest.raises(InvalidPackage, match="BUS_WIDTH"):
        order_single_unit(inputs)


@pytest.mark.parametrize("target", ["local", "unit"])
def test_visible_import_allows_unqualified_port_type(
    tmp_path: Path, target: str, caplog: pytest.LogCaptureFixture
) -> None:
    inputs = resolve(tmp_path, "scoped-port", target)
    assert order_single_unit(inputs) == inputs
    assert not validate_single_unit(inputs).diagnostics
    assert ("compilation-unit import" in caplog.text) == (target == "unit")


@pytest.mark.parametrize("target", ["bare", "other"])
def test_single_unit_does_not_import_package_members_implicitly(
    tmp_path: Path, target: str
) -> None:
    inputs = resolve(tmp_path, "scoped-port", target)
    with pytest.raises(InvalidPackage, match="undeclared identifier 'word_t'"):
        order_single_unit(inputs)


@pytest.mark.parametrize("target", ["early", "reset"])
def test_shared_define_does_not_hide_order_sensitive_access(tmp_path: Path, target: str) -> None:
    inputs = resolve(tmp_path, "shared-header", target)
    with pytest.raises(InvalidPackage, match="Ambiguous single-unit order for macro WIDTH"):
        order_single_unit(inputs)


@pytest.mark.parametrize("packages_only", [True, False])
def test_inactive_package_name_and_class_scope_do_not_constrain_order(
    tmp_path: Path, *, packages_only: bool
) -> None:
    inputs = resolve(tmp_path, "scoped-port", "inactive")
    ordered = order_single_unit(inputs, packages_only=packages_only)
    assert ordered.files == inputs.files
    assert not validate_single_unit(ordered).diagnostics


def test_inactive_include_does_not_hide_later_unconditional_include(tmp_path: Path) -> None:
    from vectra._internal.rtl.single_unit.macros import scan_macros

    inputs = resolve(tmp_path, "shared-header", "guarded")
    inventory = scan_macros(inputs)
    assert order_single_unit(inputs) == inputs
    assert {write.location.owner.name for write in inventory.writes["WIDTH"]} == {
        "conditional.sv",
        "top.sv",
    }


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
        _order=(SourceOrderBlock(links, ()),),
    )
    ordered = order_single_unit(linked)
    assert ordered.files[0] == alias / "reset.svh"
    assert set(ordered.files) == set(links)
    assert ordered.files.index(alias / "word_pkg.sv") < ordered.files.index(alias / "typed_top.sv")
    assert not validate_single_unit(ordered).diagnostics


@pytest.mark.parametrize("target", ["conflict", "unused"])
def test_active_duplicate_definitions_fail_before_narrowing(tmp_path: Path, target: str) -> None:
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
    for operation in (order_single_unit, narrow_single_unit):
        with pytest.raises(InvalidPackage, match="duplicate definition") as error:
            operation(inputs)
        assert all(item in str(error.value) for item in report.diagnostics)


def test_inactive_duplicate_definitions_are_ignored(tmp_path: Path) -> None:
    inputs = resolve(tmp_path, "duplicate-definitions")
    assert not validate_single_unit(inputs).diagnostics
    assert order_single_unit(inputs) == inputs
    assert not validate_single_unit(narrow_single_unit(inputs)).diagnostics


def test_direct_unit_references(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    inputs = resolve(tmp_path, "unit-scope", "sim")
    assert inputs.files[0].stem == "a_tb"
    ordered = order_single_unit(inputs)
    names = [path.stem for path in ordered.files]
    assert names.index("y_increment") < names.index("c_base") < names.index("b_driver")
    assert names.index("x_types") < names.index("b_driver") < names.index("a_tb")
    assert names.index("z_task") < names.index("a_tb")
    assert names.index("z_helpers") < names.index("a_tb")
    assert not validate_single_unit(ordered).diagnostics
    assert "ordering may be incomplete" not in caplog.text


@pytest.mark.parametrize(("target", "filename"), [("generic", "generic.sv"), ("locked", "a_tb.sv")])
def test_unit_order_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, target: str, filename: str
) -> None:
    inputs = resolve(tmp_path, "unit-scope", target)
    ordered = order_single_unit(inputs)
    assert ordered.files != inputs.files
    if target == "locked":
        names = [path.stem for path in ordered.files]
        assert names.index("a_tb") < names.index("z_helpers")
    assert caplog.text.count("ordering may be incomplete") == 1
    assert filename in caplog.text
    assert "sources.yaml" in caplog.text


def test_mutual_class_references_keep_compiler_errors(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    inputs = resolve(tmp_path, "unit-scope", "mutual")
    with pytest.raises(InvalidPackage, match="used before its declaration"):
        order_single_unit(inputs)
    assert "mutual references" in caplog.text


@pytest.mark.parametrize("target", ["synth", "extra"])
def test_guarded_computed_and_nested_header_events(tmp_path: Path, target: str) -> None:
    sources = resolve(tmp_path, "header-events", target)
    assert len(sources.files) == 4
    ordered = order_single_unit(sources)
    expected = ["c_extra.svh", "top.sv"] if target == "synth" else ["top.sv"]
    assert [path.name for path in ordered.files] == expected
    assert not validate_single_unit(ordered).diagnostics
    assert order_single_unit(ordered) == ordered


def test_retries_reuse_contents_but_isolate_includes_and_macro_state(tmp_path: Path) -> None:
    from vectra._internal.rtl.single_unit.compiler import OrderingTrials
    from vectra._internal.rtl.single_unit.headers import active_includes

    sources = resolve(tmp_path, "header-events", "extra")
    config, word, extra, top = sources.files
    trials = OrderingTrials()
    initial = trials.compile(sources)
    assert active_includes(initial) == {word}
    top.write_text("module broken; endmodule\n")
    reduced = replace(sources, files=(top,))
    trial = trials.retry(reduced, initial, "checking cached input")
    assert active_includes(trial) == {config, word, extra}
    assert active_includes(initial) == {word}
    assert not trial.model.getAllDiagnostics()
    assert validate_single_unit(reduced).diagnostics
