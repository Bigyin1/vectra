"""Resolve RTL modules across YAML declarations through the public source-list API."""

from pathlib import Path

import pytest
from module_file import ModuleError
from source_list import Component, source_list
from source_list import testbench_sources as resolve_testbenches


def _project(root: Path, files: dict[str, str], **configuration: object) -> Component:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return Component.model_validate(
        {
            "identity": str(root),
            "name": "ip.dev",
            "root": root,
            "kind": "soft-ip",
            **configuration,
        }
    )


@pytest.mark.parametrize(
    ("dependencies", "branch_sources"),
    [
        ("right, left, right", ("right/impl.sv", "left/impl.sv")),
        ("left, right, left", ("left/impl.sv", "right/impl.sv")),
    ],
    ids=("right-first", "left-first"),
)
def test_module_diamond_preserves_declared_order_and_visits_shared_module_once(
    tmp_path: Path, dependencies: str, branch_sources: tuple[str, str]
) -> None:
    root = tmp_path / "source"
    project = _project(
        root,
        {
            "module.yaml": f"modules: {{top: {{deps: {{local: [{dependencies}]}}, "
            "rtl_src: [top.sv]}}\n",
            "left/modules.yaml": "modules:\n"
            "  left: {deps: {local: [shared]}, rtl_src: [impl.sv]}\n",
            "right/module.yml": "modules:\n"
            "  right: {deps: {local: [shared]}, rtl_src: [impl.sv]}\n",
            "shared/modules.yml": "modules: {shared: {rtl_src: [base.sv]}}\n",
            "left/impl.sv": "",
            "right/impl.sv": "",
            "shared/base.sv": "",
            "top.sv": "",
        },
    )

    listing = source_list(project, "top")

    assert listing.files == tuple(
        root / name for name in ("shared/base.sv", *branch_sources, "top.sv")
    )


def test_source_lists_deduplicate_resolved_paths_without_reordering_groups(tmp_path: Path) -> None:
    root = tmp_path / "source"
    project = _project(
        root,
        {
            "modules.yaml": """modules:
  top:
    deps: {local: [helper]}
    pkg_src: [top_pkg.sv, ./shared.sv]
    rtl_src: [top.sv, ./helper.sv]
    model_src: [top_model.sv]
    incdirs: [./include, extra_include]
    defines: [TOP, COMMON]
  helper:
    pkg_src: [shared.sv]
    rtl_src: [helper.sv, shared.sv]
    model_src: [shared.sv, helper_model.sv]
    incdirs: [include]
    defines: [COMMON, HELPER]
""",
            "shared.sv": "",
            "helper.sv": "",
            "top_pkg.sv": "",
            "top.sv": "",
            "helper_model.sv": "",
            "top_model.sv": "",
            "include/helper.svh": "",
            "extra_include/top.svh": "",
        },
    )

    listing = source_list(project, "top")

    assert listing.pkg_src == (root / "shared.sv", root / "top_pkg.sv")
    assert listing.rtl_src == (root / "helper.sv", root / "shared.sv", root / "top.sv")
    assert listing.model_src == (
        root / "shared.sv",
        root / "helper_model.sv",
        root / "top_model.sv",
    )
    assert listing.files == (
        root / "shared.sv",
        root / "top_pkg.sv",
        root / "helper.sv",
        root / "top.sv",
        root / "helper_model.sv",
        root / "top_model.sv",
    )
    assert listing.incdirs == (root / "include", root / "extra_include")
    assert listing.defines == ("COMMON", "HELPER", "TOP")


def test_local_source_list_resolves_only_the_selected_top_and_its_dependencies(
    tmp_path: Path,
) -> None:
    root = tmp_path / "source"
    project = _project(
        root,
        {
            "modules.yaml": """modules:
  normal:
    deps: {local: [prerequisite]}
    rtl_src: [normal.sv]
  prerequisite:
    rtl_src: [{path: enabled.sv, when: SYN}]
    defines: [{def: ENABLED, when: SYN}, {def: TRACE_ENABLED, when: SYN and TRACE}]
  alternative: {rtl_src: [alternative.sv]}
  unfinished: {deps: {local: [missing]}}
""",
            "normal.sv": "",
            "enabled.sv": "",
            "alternative.sv": "",
        },
        top="normal",
        targets=["SYN"],
    )

    default = source_list(project)
    assert default.files == (root / "enabled.sv", root / "normal.sv")
    assert default.defines == ("ENABLED",)
    no_targets = source_list(project, targets=[])
    assert no_targets.files == (root / "normal.sv",)
    assert no_targets.defines == ()
    trace = source_list(project, targets=("TRACE", "SYN", "TRACE"))
    assert trace.defines == ("ENABLED", "TRACE_ENABLED")
    assert trace == source_list(project, targets=("SYN", "TRACE"))
    assert source_list(project, "alternative").files == (root / "alternative.sv",)
    with pytest.raises(ModuleError, match="Unknown RTL module 'missing'"):
        source_list(project, "unfinished")


@pytest.mark.parametrize(
    ("top", "message"),
    [
        (None, "Select an RTL top module for ip.dev"),
        ("missing", "Unknown RTL module 'missing' in ip.dev"),
    ],
    ids=("no-default", "unknown-top"),
)
def test_picking_a_top_has_specific_errors_without_a_recipe_default(
    tmp_path: Path, top: str | None, message: str
) -> None:
    project = _project(tmp_path / "source", {"modules.yml": "modules: {only: {}}\n"})

    with pytest.raises(ModuleError, match=message):
        source_list(project, top)

    assert source_list(project, "only").files == ()


def test_testbenches_in_distinct_manifests_get_independent_source_lists(
    tmp_path: Path,
) -> None:
    root = tmp_path / "source"
    project = _project(
        root,
        {
            "a/modules.yml": """modules:
  z_tb:
    testbench: true
    deps: {local: [shared]}
    rtl_src: [tb.sv]
    defines: [Z_ONLY]
""",
            "z/module.yaml": """modules:
  a_tb:
    testbench: true
    deps: {local: [shared]}
    rtl_src: [tb.sv]
    defines: [A_ONLY]
""",
            "modules.yaml": """modules:
  shared:
    rtl_src: [common.sv, {path: model.sv, when: SIM}]
    defines: [SHARED]
""",
            "a/tb.sv": "",
            "z/tb.sv": "",
            "common.sv": "",
            "model.sv": "",
        },
    )

    listings = resolve_testbenches(project, targets=["SIM"])

    assert tuple(listings) == ("a_tb", "z_tb")
    assert listings["a_tb"].files == (root / "common.sv", root / "model.sv", root / "z/tb.sv")
    assert listings["a_tb"].defines == ("SHARED", "A_ONLY")
    assert listings["z_tb"].files == (root / "common.sv", root / "model.sv", root / "a/tb.sv")
    assert listings["z_tb"].defines == ("SHARED", "Z_ONLY")
    assert resolve_testbenches(project, "z_tb", targets=["SIM"]) == {
        "z_tb": listings["z_tb"],
    }
