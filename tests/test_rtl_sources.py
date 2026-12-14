"""Generate source lists from declarations and Conan dependencies."""

import json
import logging
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml  # type: ignore[import-untyped]

from tests.fixture_git import git_repository, git_upstream, write_files
from tests.helpers import MANUAL_ORDER, locked_recipe, rtl_recipe, write_rtl_recipe
from tests.sandbox import Sandbox
from vectra._internal.rtl.manifest import SourcesManifest
from vectra.api import rtl
from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.api.single_unit import validate_single_unit
from vectra.api.workspace import Workspace
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home

_MANIFEST = """\
filesets:
  rtl: {add: [pkg, rtl], exclude: [rtl/model.sv], incdirs: [headers, common/include]}
  sim-rtl:
    add: [extras/first_pkg.sv, pkg, extras/sim_pkg.sv, rtl]
    exclude: [rtl/implementation.sv, pkg/a_pkg.sv]
    incdirs: [sim/prelude, common/include, sim/include]
  testbench: {add: [tb], exclude: [tb/unused.sv]}
  minimal: {add: [extras/sim_pkg.sv, rtl/model.sv], incdirs: []}
  packages: {add: [pkg], incdirs: [headers, common/include]}
targets:
  synth: {filesets: [rtl], defines: [COMMON]}
  sim: {filesets: [sim-rtl, testbench], defines: [COMMON, SIM], tops: [tb_b, tb_a]}
  fpga: {filesets: [minimal], tops: [model]}
  verif: {filesets: [packages]}
"""


@pytest.fixture
def project(tmp_path: Path) -> tuple[Catalog, RtlRecipe]:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": _MANIFEST,
            "extras/first_pkg.sv": "package first_pkg; endpackage\n",
            "sim/prelude/first.svh": "",
            "extras/sim_pkg.sv": "package sim_pkg; endpackage\n",
            "sim/include/sim.svh": "",
            "common/include/shared.svh": "",
            "headers/config.svh": "`define WIDTH 4\n",
            "rtl/config.svh": "`define LOCAL_WIDTH 8\n",
            "pkg/z_pkg.sv": "package z_pkg; endpackage\n",
            "pkg/a_pkg.sv": "package a_pkg; import z_pkg::*; endpackage\n",
            "rtl/implementation.sv": "module implementation; endmodule\n",
            "rtl/model.sv": "module model; endmodule\n",
            "rtl/unrelated.sv": b"// Caf\xe9.\nmodule unrelated; endmodule\n",
            "tb/tb_a.sv": "module tb_a; endmodule\n",
            "tb/tb_b.sv": "module tb_b; endmodule\n",
            "tb/unused.sv": "module unused; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, RtlRecipe)
    return catalog, recipe


def test_common_sources_include_the_full_candidate_set(project: tuple[Catalog, RtlRecipe]) -> None:
    catalog, recipe = project
    common = rtl.source_list(catalog, recipe, target="synth")
    assert tuple(path.name for path in common.files) == (
        "z_pkg.sv",
        "a_pkg.sv",
        "implementation.sv",
        "unrelated.sv",
    )
    assert common.incdirs == (
        recipe.lockfile.parent / "headers",
        recipe.lockfile.parent / "common/include",
    )
    assert common.defines == ("COMMON",)
    assert common.tops == ()
    with pytest.raises(InvalidPackage, match="No RTL declarations for 'any_top'"):
        rtl.source_list(catalog, recipe, "any_top", target="synth")
    overridden = rtl.source_list(catalog, recipe, "implementation", target="synth")
    assert overridden.tops == ("implementation",)
    assert overridden.files == common.files


def test_single_unit_preserves_order_and_tracks_omitted_sources(
    project: tuple[Catalog, RtlRecipe],
) -> None:
    catalog, recipe = project
    design = rtl.source_list(catalog, recipe, target="synth", config=MANUAL_ORDER)
    assert tuple(path.name for path in design.files) == (
        "a_pkg.sv",
        "z_pkg.sv",
        "implementation.sv",
        "unrelated.sv",
    )
    assert design.package_files == design.files[:2]
    assert design.excluded_files == (recipe.lockfile.parent / "rtl/model.sv",)
    omissions = {item.name: item.files for item in design._omitted_filesets}
    assert tuple(path.name for path in omissions["testbench"]) == ("tb_a.sv", "tb_b.sv")
    assert tuple(path.name for path in omissions["sim-rtl"]) == (
        "first_pkg.sv",
        "z_pkg.sv",
        "sim_pkg.sv",
        "model.sv",
        "unrelated.sv",
    )

    benches = rtl.testbench_sources(catalog, recipe, config=MANUAL_ORDER)
    assert set(benches) == {"tb_a", "tb_b"}
    for inputs in benches.values():
        assert set(inputs.excluded_files) == {
            recipe.lockfile.parent / path
            for path in ("rtl/implementation.sv", "pkg/a_pkg.sv", "tb/unused.sv")
        }


def test_single_unit_tracks_only_selected_files_excluded_by_glob_or_directory(
    tmp_path: Path,
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl:
    add: [rtl]
    exclude: [rtl/models, rtl/skipped*.sv, optional/unselected.sv, libs/excluded.v]
    vlibs: [libs/excluded.v, libs/kept.v]
targets:
  default: {filesets: [rtl]}
""",
            "rtl/top.sv": "module top; endmodule\n",
            "rtl/models/model.sv": "module model; endmodule\n",
            "rtl/skipped_1.sv": "module skipped; endmodule\n",
            "optional/unselected.sv": "module unselected; endmodule\n",
            "libs/excluded.v": "module excluded_library; endmodule\n",
            "libs/kept.v": "module kept_library; endmodule\n",
        },
    )
    inputs = rtl.source_list(catalog, locked_recipe(catalog, path), config=MANUAL_ORDER)
    assert inputs.files == (root / "rtl/top.sv",)
    assert inputs.vlibs == (root / "libs/kept.v",)
    assert set(inputs.excluded_files) == {
        root / path for path in ("rtl/models/model.sv", "rtl/skipped_1.sv", "libs/excluded.v")
    }


@pytest.mark.parametrize(
    ("filesets", "accepted"),
    (
        ("  rtl: {add: [rtl]}\n  memory-models: {add: [models]}", True),
        ("  rtl: {add: [rtl, models], exclude: [models]}", False),
        (
            "  rtl: {add: [rtl, models], exclude: [models]}\n  memory-models: {add: [models]}",
            False,
        ),
    ),
    ids=("unselected-fileset", "excluded-directory", "excluded-from-unselected-fileset"),
)
def test_single_unit_validation_distinguishes_unselected_and_excluded_models(
    tmp_path: Path, filesets: str, caplog: pytest.LogCaptureFixture, *, accepted: bool
) -> None:
    pytest.importorskip("pyslang")
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": f"""\
filesets:
{filesets}
targets:
  synth: {{filesets: [rtl], tops: [top]}}
""",
            "rtl/top.sv": "module top; memory_model mem(); misspelled other(); endmodule\n",
            "models/memory.sv": "module memory_model; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    inputs = rtl.source_list(catalog, recipe, target="synth", config=MANUAL_ORDER)
    assert inputs.files == (root / "rtl/top.sv",)
    model = root / "models/memory.sv"
    if accepted:
        assert not inputs.excluded_files
        (omission,) = inputs._omitted_filesets
        assert (omission.name, omission.files) == ("memory-models", (model,))
    else:
        assert inputs.excluded_files == (model,)

    with caplog.at_level(logging.DEBUG, logger="vectra"):
        report = validate_single_unit(inputs)

    expected = ("misspelled",) if accepted else ("memory_model", "misspelled")
    assert len(report.diagnostics) == len(expected)
    for module in expected:
        assert any(f"unknown module '{module}'" in error for error in report.diagnostics)
    reported_omission = any(
        record.levelno == logging.DEBUG
        and all(part in record.message for part in ("memory_model", "memory-models", "synth"))
        for record in caplog.records
    )
    assert reported_omission is accepted


def test_single_unit_skips_unavailable_paths_in_unselected_filesets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VECTRA_TEST_OMITTED_LIBRARY", raising=False)
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [rtl]}
  models: {add: ['${VECTRA_TEST_OMITTED_LIBRARY}/models.sv', models/memory.sv]}
targets:
  synth: {filesets: [rtl], tops: [top]}
  sim: {filesets: [rtl, models], tops: [top]}
""",
            "rtl/top.sv": "module top; endmodule\n",
            "models/memory.sv": "module memory_model; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    inputs = rtl.source_list(catalog, recipe, target="synth", config=MANUAL_ORDER)

    assert inputs.files == (root / "rtl/top.sv",)
    assert not inputs.excluded_files
    (omission,) = inputs._omitted_filesets
    assert (omission.name, omission.files) == ("models", (root / "models/memory.sv",))
    with pytest.raises(InvalidPackage, match="VECTRA_TEST_OMITTED_LIBRARY"):
        rtl.source_list(catalog, recipe, target="sim", config=MANUAL_ORDER)


def test_missing_module_lookup_defers_globs_and_stops_at_first_definition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pyslang.syntax import SyntaxTree

    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [top.sv]}
  models: {add: ['${VECTRA_MODELS}/*.sv']}
  other: {add: ['more/**/*.sv']}
  skipped: {blackbox: true, add: ['vendor/*.v']}
targets:
  default: {filesets: [rtl], tops: [top]}
""",
            "top.sv": "module top; ram u(); endmodule\n",
            "memory/a.sv": "module ram; endmodule\n",
            "memory/b.sv": "module another; endmodule\n",
            "more/extra.sv": "module extra; endmodule\n",
            "vendor/skip.v": "module vendor; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    monkeypatch.setenv("VECTRA_MODELS", str(root / "memory"))
    with patch.object(Path, "glob", side_effect=AssertionError("premature glob")):
        inputs = rtl.source_list(catalog, recipe)
    monkeypatch.delenv("VECTRA_MODELS")
    with patch.object(SyntaxTree, "fromFile", wraps=SyntaxTree.fromFile) as parse:
        assert not validate_single_unit(inputs).diagnostics
    assert [call.args[0] for call in parse.call_args_list] == [str(root / "memory/a.sv")]


def test_single_unit_groups_selected_entries_in_source_order(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl:
    add: ["headers/*.svh", headers/b.svh, rtl, headers/skip.svh]
    select:
      - context: model
        cases:
          gate:
            add: [headers/a.svh, rtl/top.sv, words.sv]
            exclude: [headers/skip.svh]
          rtl: {add: [inactive.sv]}
targets:
  default: {filesets: [rtl]}
""",
            "headers/a.svh": "",
            "headers/b.svh": "",
            "headers/skip.svh": "",
            "words.sv": "package words; endpackage\n",
            "rtl/extra.sv": "module extra; endmodule\n",
            "rtl/top.sv": "module top; endmodule\n",
            "inactive.sv": "module inactive; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    context = rtl.BuildContext(model="gate")
    inputs = rtl.source_list(catalog, recipe, context=context, config=MANUAL_ORDER)
    assert [tuple(p.name for p in block.files) for block in inputs._order] == [
        ("a.svh", "b.svh", "extra.sv", "top.sv", "words.sv"),
    ]
    ordered = rtl.source_list(catalog, recipe, context=context)
    assert ordered._order == inputs._order
    assert ordered.files == (root / "words.sv", *inputs.files[:-1])


def test_single_unit_keeps_first_component_ownership_after_deduplication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    shared = tmp_path / "shared/input.sv"
    library = tmp_path / "library"
    root = tmp_path / "project"
    write_rtl_recipe(library, Ref("ip.library/1.0"))
    path = write_rtl_recipe(
        root, Ref("ip.top/1.0"), '    requires_packages = ("ip.library/1.0",)\n'
    )
    write_files(shared.parent, {"input.sv": "module common_input; endmodule\n"})
    write_files(
        library,
        {
            "sources.yaml": (
                f"filesets: {{rtl: {{add: [{str(shared.parent)!r}, library.sv]}}}}\n"
                "targets: {default: {filesets: [rtl]}}\n"
            ),
            "library.sv": "module library_module; endmodule\n",
        },
    )
    write_files(
        root,
        {
            "sources.yaml": (
                f"filesets: {{rtl: {{add: [{str(shared)!r}, top.sv]}}}}\n"
                "targets: {default: {filesets: [rtl]}}\n"
            ),
            "top.sv": "module top; endmodule\n",
        },
    )
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    workspace.add(library)
    monkeypatch.chdir(workspace.path.parent)
    inputs = rtl.source_list(catalog, locked_recipe(catalog, path), config=MANUAL_ORDER)
    assert inputs.files == (shared, library / "library.sv", root / "top.sv")
    assert [block.files for block in inputs._order] == [
        (shared, library / "library.sv"),
        (root / "top.sv",),
    ]


def test_sorting_in_a_workspace_keeps_each_dependency_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    library = tmp_path / "library"
    root = tmp_path / "project"
    write_rtl_recipe(library, Ref("ip.library/1.0"))
    path = write_rtl_recipe(
        root, Ref("ip.top/1.0"), '    requires_packages = ("ip.library/1.0",)\n'
    )
    manifest = "filesets: {rtl: {add: ['*.sv']}}\ntargets: {default: {filesets: [rtl]}}\n"
    write_files(
        library,
        {
            "sources.yaml": manifest,
            "leaf.sv": "module leaf; import words::*; word_t value; endmodule\n",
            "words.sv": "package words; typedef int word_t; endpackage\n",
        },
    )
    write_files(
        root,
        {
            "sources.yaml": manifest,
            "top.sv": "module top; import widths::*; leaf child(); endmodule\n",
            "widths.sv": "package widths; import words::*; endpackage\n",
        },
    )
    workspace.add(library)
    monkeypatch.chdir(workspace.path.parent)
    recipe = locked_recipe(catalog, path)
    config = VectraConfig.model_validate({"ordering": "packages", "narrow": True})
    result = rtl.source_list(catalog, recipe, "top", config=config)
    assert result.files == (
        library / "words.sv",
        library / "leaf.sv",
        root / "widths.sv",
        root / "top.sv",
    )


@pytest.mark.parametrize("kind", ["blackbox", "encrypted"])
@pytest.mark.parametrize(
    ("selected", "model_inputs"),
    [
        ("rtl, cells", "vlibs: [vendor/*.v], exclude: [vendor/secret.v]"),
        ("rtl, cells", "add: [vendor], exclude: [vendor/secret.v]"),
        ("rtl", "vlibs: [vendor]"),
        ("rtl", "add: [vendor/*.v]"),
        (
            "rtl, cells",
            "select: [{context: vendor, cases: {default: {vlibs: [vendor/*.v], "
            "exclude: [vendor/secret.v]}, other: {add: ['${UNUSED_MODEL_ROOT}/other.v']}}}]",
        ),
    ],
)
def test_omission_lookup_never_reads_excluded_or_unselected_skipped_models(
    tmp_path: Path, selected: str, model_inputs: str, kind: str
) -> None:
    from pyslang.syntax import SyntaxTree

    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": f"""\
filesets:
  rtl: {{add: [top.sv, vendor/secret.v, public.v], exclude: [vendor, public.v]}}
  cells: {{{kind}: true, {model_inputs}}}
  models: {{add: [stub.sv, vendor/other.v]}}
targets:
  default: {{filesets: [{selected}], tops: [top]}}
""",
            "top.sv": "module top; omitted a(); excluded b(); endmodule\n",
            "stub.sv": "module omitted; endmodule\nmodule excluded; endmodule\n",
            "public.v": "module excluded; endmodule\n",
            "vendor/secret.v": "module omitted; endmodule\n",
            "vendor/other.v": "module hidden; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    with patch.object(SyntaxTree, "fromFile", wraps=SyntaxTree.fromFile) as reader:
        inputs = rtl.source_list(catalog, recipe, config=VectraConfig(narrow=True))
        report = validate_single_unit(inputs)
    assert {Path(call.args[0]) for call in reader.call_args_list} == {
        root / "stub.sv",
        root / "public.v",
    }
    assert len(report.diagnostics) == 1
    assert "unknown module 'excluded'" in report.diagnostics[0]


def test_encrypted_filesets_protect_only_the_owning_component(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    tech = tmp_path / "tech"
    root = tmp_path / "project"
    write_rtl_recipe(tech, Ref("ip.tech/1.0"))
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires_packages = ("ip.tech/1.0",)\n')
    write_files(
        tech,
        {
            "sources.yaml": """\
filesets:
  cells:
    add: [helper.sv]
    incdirs: [explicit]
    vlibs: [open.v]
  secure:
    encrypted: true
    modules: [secure, memory]
    select:
      - context: eda_vendor
        cases:
          cadence:
            add: [secure.v, excluded.v]
            vlibs: [encrypted]
            exclude: [excluded.v]
  helpers: {vlibs: [helpers]}
targets: {default: {filesets: [cells, secure, helpers]}}
""",
            "helper.sv": "module helper; endmodule\n",
            "explicit/params.vh": "",
            "discovered/defs.svh": "",
            "open.v": "module open_cell; endmodule\n",
            "helpers/extra.v": "module extra; endmodule\n",
            "secure.v": "module secure; int x = ; endmodule\n",
            "encrypted/memory.v": "module memory; int y = ; endmodule\n",
            "excluded.v": "",
        },
    )
    write_files(
        root,
        {
            "sources.yaml": """\
filesets: {rtl: {add: ['*.sv'], vlibs: [unused.v]}}
targets: {default: {filesets: [rtl], tops: [top]}}
""",
            "top.sv": "module top; secure a(); memory b(); endmodule\n",
            "unused.sv": "module unused; endmodule\n",
            "unused.v": "module unused_cell; endmodule\n",
            "unused/defs.svh": "",
        },
    )
    workspace.add(tech)
    monkeypatch.chdir(workspace.path.parent)
    inputs = rtl.source_list(
        catalog,
        locked_recipe(catalog, path),
        context=rtl.BuildContext(eda_vendor="cadence"),
        config=VectraConfig.model_validate({"narrow": True, "auto_incdirs": True}),
    )
    assert inputs.files == (tech / "helper.sv", tech / "secure.v", root / "top.sv")
    assert inputs.vlibs == tuple(tech / p for p in ("open.v", "encrypted", "helpers"))
    assert inputs.encrypted_files == (tech / "secure.v",)
    assert inputs.encrypted_vlibs == (tech / "encrypted",)
    assert inputs.incdirs == (tech / "explicit", tech / "discovered")
    assert inputs.blackboxes == ("secure", "memory")
    assert not validate_single_unit(inputs).diagnostics


def test_narrowing_never_loads_encrypted_models_without_module_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pyslang.driver import Driver

    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    tech = tmp_path / "tech"
    root = tmp_path / "project"
    write_rtl_recipe(tech, Ref("ip.tech/1.0"))
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires_packages = ("ip.tech/1.0",)\n')
    write_files(
        tech,
        {
            "sources.yaml": """\
filesets:
  rtl:
    encrypted: true
    add: [secure.v]
    vlibs: [bundle.v, encrypted]
  models: {add: [encrypted]}
targets: {default: {filesets: [rtl]}}
""",
            "bundle.v": "module bundle; endmodule\n",
            "secure.v": "module secure; endmodule\n",
            "encrypted/memory.v": "module memory; endmodule\n",
            "encrypted/defs.svh": "",
        },
    )
    write_files(
        root,
        {
            "sources.yaml": """\
filesets: {rtl: {add: ['*.sv']}}
targets: {default: {filesets: [rtl], tops: [top]}}
""",
            "types.sv": "package types; endpackage\n",
            "top.sv": '`include "defs.svh"\nmodule top; secure a(); memory b(); endmodule\n',
            "unused.sv": "module unused; endmodule\n",
            "public/defs.svh": "",
        },
    )
    workspace.add(tech)
    monkeypatch.chdir(workspace.path.parent)
    recipe = locked_recipe(catalog, path)
    protected = (
        tech / "bundle.v",
        tech / "secure.v",
        tech / "encrypted/memory.v",
        tech / "encrypted/defs.svh",
    )
    drivers: list[Driver] = []

    def track_driver() -> Driver:
        driver = Driver()
        drivers.append(driver)
        return driver

    with (
        patch("pyslang.driver.Driver", track_driver),
        patch.object(Path, "open", autospec=True, side_effect=Path.open) as opened,
    ):
        inputs = rtl.source_list(
            catalog, recipe, config=VectraConfig(narrow=True, auto_incdirs=True)
        )
        report = validate_single_unit(inputs)
    assert inputs.files == (tech / "secure.v", root / "types.sv", root / "top.sv")
    assert inputs.encrypted_files == (tech / "secure.v",)
    assert inputs.vlibs == inputs.encrypted_vlibs == (tech / "bundle.v", tech / "encrypted")
    assert inputs.blackboxes == ()
    assert inputs.incdirs == (tech / "encrypted", root / "public")
    assert [issue.code for issue in report.issues] == ["UnknownModule", "UnknownModule"]
    assert not any(call.args[0] in protected for call in opened.call_args_list)
    assert drivers
    for driver in drivers:
        assert driver.sourceManager.isCached(str(root / "public/defs.svh"))
        assert not any(driver.sourceManager.isCached(str(path)) for path in protected)


def test_undeclared_filesets_do_not_search_project_directories(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "rtl/top.sv": "module top; endmodule\n",
            "blocks/core/rtl/core.sv": "module core; endmodule\n",
            "blocks/core/models/core_model.v": "module core_model; endmodule\n",
            "tb/tb_top.sv": "module tb_top; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    sim = rtl.source_list(catalog, recipe, target="sim")
    assert sim.files == sim.incdirs == sim.vlibs == ()
    assert sim.tops == ()


def test_literal_paths_and_globs_keep_their_declared_order_in_manual_mode(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": f"""\
filesets:
  rtl:
    add:
      - rtl/z_init.vh
      - 'rtl/prelude/*.svh'
      - rtl/b_config.sv
      - 'rtl/*.sv'
      - tail.sv
      - 'pkg/z[1].sv'
      - 'pkg/*.sv'
      - end_pkg.sv
    incdirs: [include/z, '{(root / "include").as_posix()}/*', headers]
targets: {{synth: {{filesets: [rtl]}}}}
""",
            "rtl/z_init.vh": "`define WIDTH 4\n",
            "rtl/prelude/offset.svh": "`define OFFSET 1\n",
            "rtl/b_config.sv": "typedef logic [`WIDTH+`OFFSET-1:0] bus_t;\n",
            "rtl/a_top.sv": "module top; bus_t bus; endmodule\n",
            "tail.sv": "module tail; endmodule\n",
            "pkg/z[1].sv": "package z_pkg; endpackage\n",
            "pkg/a_pkg.sv": "package a_pkg; import z_pkg::*; endpackage\n",
            "pkg/nested/skipped.sv": "package skipped; endpackage\n",
            "end_pkg.sv": "package end_pkg; endpackage\n",
            "include/z/config.svh": "",
            "include/a/config.svh": "",
            "include/skip.svh": "",
            "headers/top.svh": "",
        },
    )
    sources = rtl.source_list(
        catalog, locked_recipe(catalog, path), "top", target="synth", config=MANUAL_ORDER
    )
    relative = root.resolve()
    assert tuple(p.relative_to(relative).as_posix() for p in sources.files) == (
        "rtl/z_init.vh",
        "rtl/prelude/offset.svh",
        "rtl/b_config.sv",
        "rtl/a_top.sv",
        "tail.sv",
        "pkg/z[1].sv",
        "pkg/a_pkg.sv",
        "end_pkg.sv",
    )
    assert sources.incdirs == (relative / "include/z", relative / "include/a", relative / "headers")


def test_include_directories_come_from_selected_filesets_and_cases(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [rtl, 'vendor/*.v'], exclude: [rtl/unused]}
  explicit:
    add: [rtl, 'vendor/*.v']
    incdirs: [manual]
    select:
      - context: eda_vendor
        cases:
          default: {}
          cadence: {incdirs: [manual, vendor]}
  empty: {add: [rtl], incdirs: []}
  testbench: {add: [tb], incdirs: [tb/headers]}
targets:
  synth: {filesets: [rtl]}
  sim: {filesets: [explicit, testbench]}
  fpga: {filesets: [explicit]}
  verif: {filesets: [empty]}
""",
            "rtl/top.sv": "module top; endmodule\n",
            "rtl/include/params.svh": "",
            "rtl/include/macros.vh": "",
            "rtl/unused/skip.vh": "",
            "vendor/leaf.v": "module leaf; endmodule\n",
            "vendor/config.vh": "",
            "tb/headers/bench.svh": "",
            "manual/control.f": "",
        },
    )
    recipe = locked_recipe(catalog, path)
    common = rtl.source_list(catalog, recipe, target="synth")
    assert common.files == (root / "rtl/top.sv", root / "vendor/leaf.v")
    assert common.incdirs == ()
    sim = rtl.source_list(catalog, recipe, target="sim")
    assert sim.files == common.files
    assert sim.incdirs == (root / "manual", root / "tb/headers")
    cadence = rtl.source_list(
        catalog, recipe, target="sim", context=rtl.BuildContext(eda_vendor="cadence")
    )
    assert cadence.incdirs == (root / "manual", root / "vendor", root / "tb/headers")
    assert rtl.source_list(catalog, recipe, target="fpga").incdirs == (root / "manual",)
    assert rtl.source_list(catalog, recipe, target="verif").incdirs == ()


def test_compilation_headers_require_a_file_or_glob_entry(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl:
    add: [rtl/z_base.vh, 'rtl/*_config.svh', 'rtl/*.vh', rtl]
    exclude: [rtl/unused.vh]
  sim-rtl:
    add: [rtl/z_base.vh, 'rtl/*_config.svh', rtl, tb/options.svh]
    exclude: [rtl/unused.vh]
    incdirs: []
targets:
  synth: {filesets: [rtl]}
  sim: {filesets: [sim-rtl]}
""",
            "rtl/z_base.vh": "",
            "rtl/a_config.svh": "",
            "rtl/include/local.vh": "",
            "rtl/unused.vh": "",
            "rtl/constants.sv": "package constants; endpackage\n",
            "rtl/top.sv": "module top; endmodule\n",
            "tb/options.svh": "",
        },
    )
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, RtlRecipe)

    common = rtl.source_list(catalog, recipe, target="synth")
    assert common.files == (
        root / "rtl/constants.sv",
        root / "rtl/z_base.vh",
        root / "rtl/a_config.svh",
        root / "rtl/top.sv",
    )
    assert common.incdirs == ()

    sim = rtl.source_list(catalog, recipe, target="sim")
    assert sim.files == (*common.files, root / "tb/options.svh")
    assert sim.incdirs == ()
    benches = rtl.testbench_sources(catalog, recipe, module="top")
    assert benches["top"].files == sim.files


def test_package_sorting_respects_interleaved_header_filesets(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  config: {add: [config.vh]}
  packages: {add: [consumer.sv, base.sv]}
  declarations: {add: [types.svh, defs.svh]}
  rtl: {add: [top.sv, independent.sv, helper.sv]}
targets: {synth: {filesets: [config, packages, declarations, rtl]}}
""",
            "config.vh": "`define WIDTH 4\n",
            "types.svh": "typedef consumer::word_t alias_t;\n",
            "defs.svh": "`define DEPTH 8\n",
            "independent.sv": "package independent; localparam int N = `DEPTH; endpackage\n",
            "consumer.sv": "package consumer; typedef base::base_t word_t; endpackage\n",
            "base.sv": "package base; typedef logic [`WIDTH-1:0] base_t; endpackage\n",
            "top.sv": "module top; alias_t value; endmodule\n",
            "helper.sv": "module helper; endmodule\n",
        },
    )
    sources = rtl.source_list(catalog, locked_recipe(catalog, path), target="synth")
    assert tuple(path.name for path in sources.files) == (
        "config.vh",
        "base.sv",
        "consumer.sv",
        "types.svh",
        "defs.svh",
        "independent.sv",
        "top.sv",
        "helper.sv",
    )
    assert tuple(path.name for path in sources.package_files) == (
        "base.sv",
        "consumer.sv",
        "independent.sv",
    )


def test_packages_move_before_non_package_users(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  prelude: {add: [config.svh]}
  rtl: {add: [helper.sv, '*.sv*', top.sv]}
targets: {synth: {filesets: [prelude, rtl]}}
""",
            "config.svh": "`define WIDTH 4\n",
            "helper.sv": "module helper; endmodule\n",
            "aliases.svh": "typedef consumer::word_t alias_t;\n",
            "top.sv": "module top; import consumer::*; alias_t value; endmodule\n",
            "independent.sv": "package independent; endpackage\n",
            "consumer.sv": "package consumer; typedef base::base_t word_t; endpackage\n",
            "base.sv": "package base; typedef logic [`WIDTH-1:0] base_t; endpackage\n",
        },
    )

    sources = rtl.source_list(catalog, locked_recipe(catalog, path), target="synth")
    assert tuple(path.name for path in sources.files) == (
        "config.svh",
        "base.sv",
        "consumer.sv",
        "independent.sv",
        "helper.sv",
        "aliases.svh",
        "top.sv",
    )
    assert tuple(path.name for path in sources.package_files) == (
        "base.sv",
        "consumer.sv",
        "independent.sv",
    )


def test_target_edits_sources_and_can_provide_multiple_tops(
    project: tuple[Catalog, RtlRecipe],
) -> None:
    catalog, recipe = project
    sim = rtl.source_list(catalog, recipe, target="sim")
    assert tuple(path.name for path in sim.files) == (
        "first_pkg.sv",
        "z_pkg.sv",
        "sim_pkg.sv",
        "model.sv",
        "unrelated.sv",
        "tb_a.sv",
        "tb_b.sv",
    )
    assert sim.incdirs == (
        recipe.lockfile.parent / "sim/prelude",
        recipe.lockfile.parent / "common/include",
        recipe.lockfile.parent / "sim/include",
    )
    assert sim.tops == ("tb_b", "tb_a")
    assert sim.defines == ("COMMON", "SIM")

    benches = rtl.testbench_sources(catalog, recipe)
    assert tuple(benches) == ("tb_b", "tb_a")
    assert tuple(sources.tops for sources in benches.values()) == (("tb_b",), ("tb_a",))
    assert all(sources.files == sim.files for sources in benches.values())
    assert tuple(rtl.testbench_sources(catalog, recipe, "tb_a")) == ("tb_a",)


def test_target_replacement_controls_discovered_packages(
    project: tuple[Catalog, RtlRecipe],
) -> None:
    catalog, recipe = project
    minimal = rtl.source_list(catalog, recipe, target="fpga")
    assert tuple(path.name for path in minimal.files) == ("sim_pkg.sv", "model.sv")
    assert minimal.tops == ("model",)
    only = rtl.source_list(catalog, recipe, target="verif")
    assert tuple(path.name for path in only.files) == ("z_pkg.sv", "a_pkg.sv")
    assert only.tops == ()
    assert minimal.incdirs == ()
    assert only.incdirs == (
        recipe.lockfile.parent / "headers",
        recipe.lockfile.parent / "common/include",
    )
    with pytest.raises(InvalidPackage, match="Unknown RTL target 'missing'"):
        rtl.source_list(catalog, recipe, target="missing")


def test_simulation_discovers_tops_from_testbench_filenames(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [rtl], exclude: [rtl/build]}
  models: {add: [models]}
  testbench: {add: [tb, testbench]}
targets:
  synth: {filesets: [rtl]}
  verif: {filesets: [rtl, models]}
  sim: {filesets: [rtl, models, testbench]}
""",
            "rtl/design.sv": "module core_design; endmodule",
            "models/behavior.sv": "module behavior; endmodule",
            "tb/tb_empty.sv": "module tb_empty; endmodule\n",
            "tb/tb_smoke.sv": "module helper; endmodule\nmodule tb_smoke; endmodule",
            "testbench/clock_TB.v": "module clock_test; endmodule\nmodule clock_TB; endmodule",
            "tb/support.sv": "module hidden_tb; endmodule",
            "rtl/build/generated.sv": "module generated; endmodule",
        },
    )
    recipe = locked_recipe(catalog, path)
    assert [path.name for path in rtl.source_list(catalog, recipe, target="synth").files] == [
        "design.sv"
    ]
    assert [path.name for path in rtl.source_list(catalog, recipe, target="verif").files] == [
        "design.sv",
        "behavior.sv",
    ]
    benches = rtl.testbench_sources(catalog, recipe)
    assert tuple(benches) == ("tb_empty", "tb_smoke", "clock_TB")
    manifest = root / "sources.yaml"
    original = manifest.read_text()
    manifest.write_text("testbench_patterns: ['clock_*', '*_smoke', 'design']\n" + original)
    assert tuple(rtl.testbench_sources(catalog, recipe)) == ("tb_smoke", "clock_TB")
    manifest.write_text("testbench_patterns: []\n" + original)
    assert not rtl.source_list(catalog, recipe, target="sim").tops
    assert [path.name for path in benches["clock_TB"].files] == [
        "design.sv",
        "behavior.sv",
        "support.sv",
        "tb_empty.sv",
        "tb_smoke.sv",
        "clock_TB.v",
    ]

    manifest.write_text(
        original.replace(
            "sim: {filesets: [rtl, models, testbench]}",
            "sim: {filesets: [rtl, models, testbench], tops: []}",
        )
    )
    with pytest.raises(InvalidPackage, match="Select a testbench top"):
        rtl.testbench_sources(catalog, recipe)
    assert tuple(rtl.testbench_sources(catalog, recipe, "clock_test")) == ("clock_test",)
    with pytest.raises(InvalidPackage, match="No RTL declarations for 'wrong'"):
        rtl.testbench_sources(catalog, recipe, "wrong")
    with pytest.raises(InvalidPackage, match="Testbench target cannot be None"):
        rtl.testbench_sources(catalog, recipe, "clock_test", target=None)  # type: ignore[arg-type]


def test_custom_filesets_control_top_discovery(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [design]}
  suites: {add: [suites], discover_tops: true}
  testbench: {add: [tb], discover_tops: false}
targets:
  custom: {filesets: [rtl, suites, testbench]}
""",
            "design/chip.sv": "module chip; endmodule",
            "suites/tb_first.sv": "module tb_first; endmodule",
            "tb/tb_ignored.sv": "module tb_ignored; endmodule",
        },
    )
    sources = rtl.source_list(catalog, locked_recipe(catalog, path), target="custom")
    assert sources.tops == ("tb_first",)
    assert tuple(path.name for path in sources.files) == (
        "chip.sv",
        "tb_first.sv",
        "tb_ignored.sv",
    )


def test_declared_tops_must_be_in_the_selected_sources(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [design.sv], incdirs: [include]}
  testbench: {add: [bench.sv], incdirs: [include]}
targets:
  synth: {filesets: [rtl], tops: [core_design]}
  sim: {filesets: [testbench], tops: [bench, core_design, unused]}
""",
            "design.sv": "module core_design; endmodule\n",
            "bench.sv": """\
// module core_design; endmodule
extern module unused;
`define UNUSED module unused; endmodule
program bench;
  string example = "module core_design; endmodule";
endprogram
""",
            "include/unused.svh": "module unused; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, RtlRecipe)
    assert rtl.source_list(catalog, recipe, target="synth").tops == ("core_design",)
    with pytest.raises(InvalidPackage, match="No RTL declarations for 'core_design', 'unused'"):
        rtl.testbench_sources(catalog, recipe)


def test_declared_tops_in_headers_but_not_verilog_libraries(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl:
    add: [wrapper.sv, selected.svh]
    incdirs: [include]
    vlibs: [vendor/bundle.v, models]
targets:
  sim: {filesets: [rtl], tops: [selected, included]}
  synth: {filesets: [rtl], tops: [bundled, model]}
""",
            "wrapper.sv": '`include "header.svh"\n',
            "selected.svh": "module selected; endmodule\n",
            "include/header.svh": "module automatic included; endmodule\n",
            "vendor/bundle.v": "macromodule bundled; endmodule\n",
            "models/model.sv": "module model; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, RtlRecipe)
    sources = rtl.source_list(catalog, recipe, target="sim")
    with pytest.raises(InvalidPackage, match="No RTL declarations for 'bundled', 'model'"):
        rtl.source_list(catalog, recipe, target="synth")
    assert sources.tops == ("selected", "included")
    assert sources.files == (root / "wrapper.sv", root / "selected.svh")
    assert tuple(rtl.testbench_sources(catalog, recipe)) == sources.tops


def test_conflicting_defines_warn_and_preserve_tool_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    library = tmp_path / "library"
    write_rtl_recipe(library, Ref("ip.library/1.0"))
    (library / "sources.yaml").write_text(
        "targets:\n  synth: &flags {defines: [WIDTH=8, FLAG, 'EXPR=a=b']}\n  verif: *flags\n"
    )
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    workspace.add(library)
    monkeypatch.chdir(workspace.path.parent)

    root = tmp_path / "top"
    path = write_rtl_recipe(
        root, Ref("ip.top/1.0"), '    requires_packages = ("ip.library/1.0",)\n'
    )
    (root / "sources.yaml").write_text(
        "targets:\n  synth: {defines: [WIDTH=8, FLAG, 'EXPR=a=b']}\n"
        "  sim: {defines: [WIDTH=32, FLAG=0, WIDTH=32]}\n"
    )
    recipe = locked_recipe(catalog, path)
    assert rtl.source_list(catalog, recipe, target="synth").defines == (
        "WIDTH=8",
        "FLAG",
        "EXPR=a=b",
    )
    assert not caplog.messages

    assert rtl.source_list(catalog, recipe, target="sim").defines == (
        "WIDTH=8",
        "FLAG",
        "EXPR=a=b",
        "WIDTH=32",
        "FLAG=0",
    )
    assert caplog.messages == [
        "Conflicting RTL definitions for WIDTH: 'WIDTH=8' (ip.library/1.0), "
        "'WIDTH=32' (ip.top/1.0)",
        "Conflicting RTL definitions for FLAG: 'FLAG' (ip.library/1.0), 'FLAG=0' (ip.top/1.0)",
    ]


def test_discovered_packages_are_sorted_by_their_systemverilog_references(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": (
                "filesets: {rtl: {add: [helper.sv, '*.sv']}}\n"
                "targets: {default: {filesets: [rtl]}}\n"
            ),
            "z.sv": r"""
package automatic consumer;
  import deps::*, \board.types ::FEATURE, std::*;
  localparam int N = constants /* multiline
    comment */ ::COUNT;
endpackage
""",
            "a.sv": r"""
package \board.types ;
  // package consumer; import tail::*;
  /* import consumer::*; */
  localparam string MARKER = "import consumer::*; package deps; \"";
  localparam int FEATURE = 1;
endpackage
`define TEXT(value) \
    import consumer::*;
package constants;
  localparam int COUNT = 2;
endpackage
""",
            "q.sv": "package deps; import constants::*; endpackage\n",
            "b.sv": "package static base; endpackage\n",
            "n.sv": "package tail; import consumer::*; endpackage\n",
            "top.sv": """\
// package consumer;
/* package constants; endpackage */
`define FAKE_PACKAGE package deps; endpackage
module top;
  import tail::*;
  initial $display("package consumer;");
endmodule
""",
            "helper.sv": "module helper; endmodule\n",
        },
    )
    files = rtl.source_list(catalog, locked_recipe(catalog, path), target="synth").files
    assert tuple(file.name for file in files) == (
        "a.sv",
        "b.sv",
        "q.sv",
        "z.sv",
        "n.sv",
        "helper.sv",
        "top.sv",
    )


def test_selected_svh_packages_follow_package_order(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": (
                "filesets:\n  rtl:\n    add: [config.svh, 'packages/*.sv*', top.sv, .]\n"
                "    incdirs: [include]\n"
                "targets: {synth: {filesets: [rtl]}}\n"
            ),
            "packages/consumer.svh": """\
`ifndef CONSUMER_SVH
`define CONSUMER_SVH
package consumer;
  import mid::*;
endpackage
`endif
""",
            "packages/base_pkg.svh": (
                "`ifndef BASE_PKG_SVH\n`define BASE_PKG_SVH\npackage base; endpackage\n`endif\n"
            ),
            "packages/mid.sv": "package mid; import base::*; endpackage\n",
            "config.svh": "`define ENABLED 1\n",
            "include/other.svh": "package include_only; endpackage\n",
            "top.sv": "module top; import consumer::*; endmodule\n",
        },
    )

    sources = rtl.source_list(catalog, locked_recipe(catalog, path), target="synth")
    packages = (
        root / "packages/base_pkg.svh",
        root / "packages/mid.sv",
        root / "packages/consumer.svh",
    )
    top, config = root / "top.sv", root / "config.svh"
    assert sources.files == (*packages, config, top)
    assert sources.package_files == packages
    assert root / "include" in sources.incdirs


def test_package_order_cycle_identifies_the_files(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": (
                "filesets: {rtl: {add: ['*.sv']}}\ntargets: {default: {filesets: [rtl]}}\n"
            ),
            "first.sv": "package first; import second::*; endpackage\n",
            "second.sv": "package second; import first::*; endpackage\n",
        },
    )
    with pytest.raises(InvalidPackage, match="Cycle in package order") as error:
        rtl.source_list(catalog, locked_recipe(catalog, path), target="synth")
    assert "first.sv" in str(error.value)
    assert "second.sv" in str(error.value)


def test_distinct_compilation_paths_can_share_filenames(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [design/config.sv, design/helper.v]}
  testbench: {add: [sim/config.sv, sim/helper.v]}
targets:
  synth: {filesets: [rtl]}
  verif: {filesets: [rtl, testbench]}
  sim: {filesets: [testbench]}
""",
            "sim/config.sv": "package sim_config; endpackage\n",
            "design/config.sv": "package design_config; endpackage\n",
            "sim/helper.v": "module sim_helper; endmodule\n",
            "design/helper.v": "module design_helper; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    sources = rtl.source_list(catalog, recipe, target="verif")
    assert sources.files == (
        root / "design/config.sv",
        root / "design/helper.v",
        root / "sim/config.sv",
        root / "sim/helper.v",
    )

    assert rtl.source_list(catalog, recipe, target="sim").package_files == (root / "sim/config.sv",)
    assert rtl.source_list(catalog, recipe, target="synth").package_files == (
        root / "design/config.sv",
    )
    assert caplog.messages == []


@pytest.mark.conan_remote
def test_dependency_source_blocks_precede_the_consumer(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "sandbox")
    library = env.publish(
        env.package(
            Ref("ip.library/1.0"),
            sources={
                "sources.yaml": (
                    "filesets:\n  rtl:\n"
                    "    add: [library_config.vh, 'library_*.sv', .]\n"
                    "    incdirs: [include]\n"
                    "targets: {default: {filesets: [rtl]}}\n"
                ),
                "library_pkg.sv": """
package library_pkg;
  import library_types::*;
`ifdef TOOL_PROVIDES_LOCAL_TYPES
  import local_types::*;
`endif
endpackage
""",
                "library_types.sv": "package library_types; endpackage\n",
                "leaf.sv": "module leaf; endmodule\n",
                "library_config.vh": "",
                "include/fragment.svh": "",
            },
        )
    )
    root = tmp_path / "root"
    path = write_rtl_recipe(
        root, Ref("ip.top/1.0"), '    requires_packages = ("ip.library/1.0",)\n'
    )
    write_files(
        root,
        {
            "sources.yaml": (
                "filesets: {rtl: {add: [local_config.svh, .]}}\n"
                "targets: {default: {filesets: [rtl]}}\n"
            ),
            "local_pkg.sv": (
                "package local_pkg; import library_pkg::*, local_types::*; endpackage\n"
            ),
            "local_types.sv": "package local_types; endpackage\n",
            "top.sv": "module top; leaf u(); endmodule\n",
            "local_config.svh": "",
        },
    )
    sources = rtl.source_list(env.catalog, locked_recipe(env.catalog, path), target="synth")
    assert tuple(file.name for file in sources.files) == (
        "library_types.sv",
        "library_pkg.sv",
        "library_config.vh",
        "leaf.sv",
        "local_types.sv",
        "local_pkg.sv",
        "local_config.svh",
        "top.sv",
    )
    assert library.ref.revision is not None
    library_sources = sources.files[0].parent
    assert library_sources / "include" in sources.incdirs


@pytest.mark.parametrize(
    ("manifest", "key", "line"),
    [
        ("filesets: {}\nfilesets: {}\n", "filesets", 2),
        ("targets:\n  sim: {defines: [SIM]}\n  'sim': {tops: [tb]}\n", "sim", 3),
        ("filesets:\n  rtl: {add: [a.sv], add: [b.sv]}\n", "add", 2),
    ],
)
def test_sources_manifest_rejects_duplicate_keys(
    tmp_path: Path, manifest: str, key: str, line: int
) -> None:
    path = tmp_path / "sources.yaml"
    path.write_text(manifest)

    with pytest.raises(InvalidPackage, match=f"duplicate key {key!r}") as error:
        SourcesManifest.load(tmp_path)
    assert str(path) in str(error.value)
    assert f"line {line}, column " in str(error.value)


def test_sources_manifest_allows_a_target_to_override_a_yaml_merge(tmp_path: Path) -> None:
    (tmp_path / "sources.yaml").write_text("""
targets:
  synth: &common
    defines: [COMMON]
    tops: [tb]
  sim:
    <<: *common
    defines: [SIM]
""")
    selected = SourcesManifest.load(tmp_path).select(rtl.RtlTarget.SIM).definition
    assert selected.defines == ["SIM"]
    assert selected.tops == ["tb"]


def test_target_vlibs_and_environment_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    installation = tmp_path / "tool installation"
    monkeypatch.setenv("VECTRA_TEST_TOOL_HOME", str(installation))
    monkeypatch.delenv("VECTRA_TEST_UNSET", raising=False)
    write_files(
        installation,
        {
            "design.sv": "module top; endmodule\n",
            "include/macros.vh": "",
            "models/leaf.v": "module leaf; endmodule\n",
            "preferred/leaf.v": "module leaf; endmodule\n",
        },
    )
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl:
    add: &design ['${VECTRA_TEST_TOOL_HOME}/design.sv']
    incdirs: ['${VECTRA_TEST_TOOL_HOME}/include']
    vlibs: [cells.v, '${VECTRA_TEST_TOOL_HOME}/models']
  sim-rtl:
    add: *design
    vlibs: ['${VECTRA_TEST_TOOL_HOME}/preferred', cells.v]
  no-libraries: {add: *design}
  missing:
    add: *design
    vlibs: ['${VECTRA_TEST_UNSET}/models']
targets:
  synth: {filesets: [rtl]}
  sim: {filesets: [sim-rtl]}
  fpga: {filesets: [no-libraries]}
  verif: {filesets: [missing]}
""",
            "cells.v": "module cell_model; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)

    common = rtl.source_list(catalog, recipe, target="synth")
    assert common.files == (installation / "design.sv",)
    assert common.incdirs == (installation / "include",)
    assert common.vlibs == (root / "cells.v", installation / "models")

    sim = rtl.source_list(catalog, recipe, target="sim")
    assert sim.files == common.files
    assert sim.vlibs == (installation / "preferred", root / "cells.v")
    assert rtl.source_list(catalog, recipe, target="fpga").vlibs == ()
    with pytest.raises(InvalidPackage, match=r"VECTRA_TEST_UNSET.*sources\.yaml"):
        rtl.source_list(catalog, recipe, target="verif")


def test_vlibs_respect_fileset_and_selected_case_exclusions(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  models:
    vlibs: [vendor/search, vendor/legacy, 'vendor/*.v', 'vendor/legacy/*.v']
    exclude: [vendor/legacy, 'vendor/*.obsolete.v', vendor/absent.v]
    select:
      - context: eda_vendor
        cases:
          default: {}
          cadence:
            exclude: [vendor/common.v, 'vendor/cadence/*.legacy.v']
            vlibs: ['vendor/cadence/*.v']
targets:
  default: {filesets: [models]}
""",
            "vendor/search/cell.v": "",
            "vendor/legacy/hidden.v": "",
            "vendor/common.v": "",
            "vendor/cell.obsolete.v": "",
            "vendor/cadence/cell.v": "",
            "vendor/cadence/cell.legacy.v": "",
        },
    )
    (root / "vendor/alias.v").symlink_to("legacy/hidden.v")
    recipe = locked_recipe(catalog, path)
    generic = rtl.source_list(catalog, recipe)
    cadence = rtl.source_list(catalog, recipe, context=rtl.BuildContext(eda_vendor="cadence"))

    assert generic.vlibs == (root / "vendor/search", root / "vendor/common.v")
    assert cadence.vlibs == (root / "vendor/search", root / "vendor/cadence/cell.v")


def test_encrypted_directory_and_glob_respect_exclusions_in_manual_order(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  closed:
    encrypted: true
    add: [vendor]
    vlibs: ['libs/*.v']
    exclude: [vendor/drop.v, libs/drop.v]
  clear: {add: [public.sv]}
targets:
  default: {filesets: [closed, clear]}
  synth: {filesets: [closed]}
""",
            "vendor/keep.v": "package hidden; endpackage",
            "vendor/drop.v": "",
            "libs/keep.v": "",
            "libs/drop.v": "",
            "public.sv": "package visible; endpackage",
        },
    )
    recipe = locked_recipe(catalog, path)
    inputs = rtl.source_list(catalog, recipe, config=MANUAL_ORDER)
    assert inputs.package_files == (root / "public.sv",)
    closed = rtl.source_list(catalog, recipe, target="synth")
    assert closed.files == inputs.encrypted_files == (root / "vendor/keep.v",)
    assert closed.vlibs == inputs.encrypted_vlibs == (root / "libs/keep.v",)


def test_unselected_encrypted_models_are_never_inspected(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [top.sv]}
  vendor: {encrypted: true, add: [cell.v], modules: [vendor_cell]}
targets: {default: {filesets: [rtl], tops: [top]}}
""",
            "cell.v": "module vendor_cell; endmodule",
            "top.sv": "module top; vendor_cell a(); endmodule\n",
        },
    )
    inputs = rtl.source_list(catalog, locked_recipe(catalog, path))
    assert not inputs.encrypted_files
    assert not inputs.blackboxes
    assert [issue.code for issue in validate_single_unit(inputs).issues] == ["UnknownModule"]


def test_leaf_models_skip_compilation_and_keep_ordinary_rtl_eligible_for_narrowing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pyslang.driver import Driver

    catalog = Catalog(configured_home(tmp_path / "conan"))
    memory = tmp_path / "memory"
    write_rtl_recipe(memory, Ref("ip.mem/1.0"))
    write_files(
        memory,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [unused.sv]}
  ram:
    blackbox: true
    modules: ["ram_*"]
    incdirs: [include]
    select:
      - context: vendor
        cases:
          default:
            add: ["models/*.sv"]
            exclude: [models/drop.sv]
            vlibs: [lib.v, cells]
targets: {default: {filesets: [rtl, ram], tops: [ram_1]}}
""",
            "models/one.sv": "module ram_1; int x = ; endmodule\n",
            "models/drop.sv": "",
            "lib.v": "module ram_2; int x = ; endmodule\n",
            "cells/ram_3.v": "module ram_3; int x = ; endmodule\n",
            "include/model.svh": "",
            "unused.sv": "module unused; endmodule\n",
        },
    )
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires_packages = ("ip.mem/1.0",)\n')
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [top.sv, pkg.sv]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "pkg.sv": "package pkg; typedef logic word_t; endpackage\n",
            "top.sv": "module top; pkg::word_t v; ram_1 a(); ram_2 b(); ram_3 c(); endmodule\n",
        },
    )
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    workspace.add(memory)
    monkeypatch.chdir(workspace.path.parent)
    recipe = locked_recipe(catalog, path)
    drivers: list[Driver] = []

    def track_driver() -> Driver:
        driver = Driver()
        drivers.append(driver)
        return driver

    with patch("pyslang.driver.Driver", track_driver):
        inputs = rtl.source_list(catalog, recipe, config=VectraConfig(narrow=True))
        assert not validate_single_unit(inputs).diagnostics
    assert inputs.files == (memory / "models/one.sv", root / "pkg.sv", root / "top.sv")
    assert inputs.blackbox_files == (memory / "models/one.sv",)
    assert inputs.blackbox_vlibs == inputs.vlibs == (memory / "lib.v", memory / "cells")
    assert inputs.incdirs == (memory / "include",)
    assert not inputs.encrypted_vlibs and not inputs.encrypted_files
    assert drivers
    for driver in drivers:
        for name in ("models/one.sv", "lib.v", "cells/ram_3.v"):
            assert not driver.sourceManager.isCached(str(memory / name))
    with pytest.raises(InvalidPackage, match="No RTL declarations for 'ram_1'"):
        rtl.source_list(catalog, recipe, "ram_1")


@pytest.mark.parametrize("single_unit", [True, False])
def test_blackbox_narrowing_selects_whole_filesets_per_top(
    tmp_path: Path, *, single_unit: bool
) -> None:
    from pyslang.driver import Driver

    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [top.sv]}
  a: {blackbox: true, modules: ['sram_*', extra], add: [a.v, b.v], vlibs: [lib.v, cells]}
  b: {blackbox: true, modules: [rom], add: [rom.v]}
  unknown: {blackbox: true, add: [unknown.v]}
targets: {default: {filesets: [rtl, a, b, unknown]}}
""",
            "top.sv": "module one; sram_12 a(); endmodule\nmodule two; rom b(); endmodule\n",
            "a.v": "invalid",
            "b.v": "invalid",
            "lib.v": "invalid",
            "cells/sram_12.v": "invalid",
            "rom.v": "invalid",
            "unknown.v": "invalid",
        },
    )
    recipe = locked_recipe(catalog, path)
    config = VectraConfig(narrow=True, single_unit=single_unit)
    with patch("pyslang.driver.Driver", side_effect=Driver) as driver:
        one = rtl.source_list(catalog, recipe, "one", config=config)
        two = rtl.source_list(catalog, recipe, "two", config=config)
    assert driver.call_count == 2
    assert one.blackbox_files == (root / "a.v", root / "b.v", root / "unknown.v")
    assert one.blackboxes == ("sram_*", "extra")
    assert one.vlibs == one.blackbox_vlibs == (root / "lib.v", root / "cells")
    assert two.files == (root / "top.sv", root / "rom.v", root / "unknown.v")
    assert two.blackbox_files == two.files[1:]
    assert two.blackboxes == ("rom",)
    assert not two.vlibs and not two.blackbox_vlibs
    assert not validate_single_unit(two).diagnostics


def test_blackbox_narrowing_keeps_models_in_encrypted_components(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [top.sv]}
  secure: {encrypted: true, add: [protected.v], modules: ['hidden*']}
  private: {blackbox: true, add: [local.v], modules: [local_ram]}
targets: {default: {filesets: [rtl, secure, private], tops: [top]}}
""",
            "top.sv": "module top; endmodule\n",
            "protected.v": "invalid",
            "local.v": "invalid",
        },
    )
    inputs = rtl.source_list(
        catalog, locked_recipe(catalog, path), config=VectraConfig(narrow=True)
    )
    assert inputs.blackboxes == ("hidden*", "local_ram")
    assert inputs.encrypted_files == (root / "protected.v",)
    assert inputs.blackbox_files == (root / "local.v",)


def test_blackbox_with_no_names_keeps_unknown_module_errors(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [top.sv]}
  cells: {blackbox: true, add: [ram.sv]}
  dropped: {blackbox: true, modules: ['ram*'], add: [ram.sv], exclude: [ram.sv]}
targets: {default: {filesets: [rtl, cells, dropped], tops: [top]}}
""",
            "top.sv": "module top; ram r(); endmodule\n",
            "ram.sv": "module ram; endmodule\n",
        },
    )
    inputs = rtl.source_list(catalog, locked_recipe(catalog, path))
    assert not inputs.blackboxes
    assert [issue.code for issue in validate_single_unit(inputs).issues] == ["UnknownModule"]


def test_cannot_mark_one_fileset_both_encrypted_and_blackbox(tmp_path: Path) -> None:
    (tmp_path / "sources.yaml").write_text("filesets: {ram: {blackbox: true, encrypted: true}}")
    with pytest.raises(InvalidPackage, match="either encrypted: true or blackbox: true"):
        SourcesManifest.load(tmp_path)


def test_modules_require_a_skipped_fileset(tmp_path: Path) -> None:
    (tmp_path / "sources.yaml").write_text("filesets: {rtl: {modules: [secret]}}")
    with pytest.raises(InvalidPackage, match="modules requires encrypted: true"):
        SourcesManifest.load(tmp_path)


def test_sources_schema_matches_manifest() -> None:
    schema = Path(__file__).resolve().parents[1] / "schemas/sources.schema.json"
    assert json.loads(schema.read_text()) == SourcesManifest.model_json_schema()


@pytest.mark.parametrize(
    ("groups", "message"),
    [
        ("[{cases: {small: {}}}]", "Field required"),
        (
            "[{conan_option: variant, context: eda_vendor, cases: {small: {}}}]",
            "Extra inputs",
        ),
        ("[{conan_option: variant, cases: {}}]", "at least 1 item"),
        ("[{conan_option: tracks, cases: {7: {}}}]", "valid string"),
        (
            "[{conan_option: variant, cases: {small: {}}}, "
            "{conan_option: variant, cases: {large: {}}}]",
            "Duplicate select group for Conan option 'variant'",
        ),
        (
            "[{context: eda_vendor, cases: {cadence: {}}}, "
            "{context: eda_vendor, cases: {synopsys: {}}}]",
            "Put all its cases in one select group in this File Set.",
        ),
        (
            "[{conan_option: variant, cases: {small: {}, small: {}}}]",
            "duplicate key 'small'",
        ),
    ],
)
def test_invalid_select_groups(tmp_path: Path, groups: str, message: str) -> None:
    (tmp_path / "sources.yaml").write_text(f"filesets:\n  models:\n    select: {groups}\n")
    with pytest.raises(InvalidPackage, match=message):
        SourcesManifest.load(tmp_path)


def test_flow_context_selects_files_with_independent_options(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  models:
    select: &model_select
      - context: eda_vendor
        cases:
          default: {add: [generic.sv]}
          vendor: {add: [vendor.sv]}
      - context: simulation_mode
        cases:
          default: {}
          gate: {add: [gate_checks.sv]}
  wrappers:
    add: [wrapper.sv]
    select: *model_select
targets: {verif: {filesets: [models, wrappers]}}
""",
            "generic.sv": "module cell_model; endmodule\n",
            "vendor.sv": "module cell_model; endmodule\n",
            "gate_checks.sv": "module gate_checks; endmodule\n",
            "wrapper.sv": "module wrapper; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)

    assert rtl.source_list(catalog, recipe, target="verif").files == (
        root / "generic.sv",
        root / "wrapper.sv",
    )
    context = rtl.BuildContext(eda_vendor="vendor", simulation_mode="gate")
    assert rtl.source_list(catalog, recipe, target="verif", context=context).files == (
        root / "vendor.sv",
        root / "gate_checks.sv",
        root / "wrapper.sv",
    )
    unknown = rtl.BuildContext(eda_vendor="vendor", simulation_mode="unknown")
    with pytest.raises(InvalidPackage, match=r"simulation_mode.*has no case for 'unknown'"):
        rtl.source_list(catalog, recipe, target="verif", context=unknown)


def test_build_context_snapshots_options() -> None:
    defaults = {"eda_vendor": "cadence", "simulation_mode": "rtl"}
    context = rtl.BuildContext(defaults, simulation_mode="gate")
    defaults["eda_vendor"] = "synopsys"
    assert dict(context) == {"eda_vendor": "cadence", "simulation_mode": "gate"}
    assert deepcopy(context) == context


@pytest.mark.parametrize("options", [{"": "gate"}, {"simulation_mode": ""}])
def test_build_context_rejects_empty_names_or_values(options: dict[str, str]) -> None:
    with pytest.raises(InvalidPackage, match="non-empty name and value"):
        rtl.BuildContext(**options)


@pytest.mark.conan_remote
def test_conan_options_select_model_binaries_and_sources(  # noqa: PLR0914 - Two native profiles and a consumer.
    conan_server: LocalServer, tmp_path: Path
) -> None:
    publisher = Catalog(conan_server.configure(tmp_path / "publisher"))
    profile = publisher._client.home / "profiles/default"
    initial_profile = profile.read_text()
    ref = Ref("ip.cells/1.0")
    root = git_repository(
        tmp_path / "cells",
        {
            "conanfile.py": rtl_recipe(
                ref,
                """\
    component_kind = ComponentKind.TECHLIB
    options = {"tracks": ["7", "9"]}
    default_options = {"tracks": "7"}
""",
            ),
            "sources.yaml": """\
filesets:
  models:
    select:
      - conan_option: tracks
        cases:
          "7": {add: [models/7t.sv]}
          "9": {add: [models/9t.sv]}
      - context: eda_vendor
        cases:
          custom: {add: [models/custom.sv]}
          other: {add: [models/other.sv]}
          generic: {}
targets: {verif: {filesets: [models]}}
""",
            "models/7t.sv": "module std_cell; endmodule",
            "models/9t.sv": "module std_cell; endmodule",
            "models/custom.sv": "module interface_model; endmodule",
            "models/other.sv": "module interface_model; endmodule",
        },
    )
    git_upstream(root, tmp_path / "cells.git")
    recipe = locked_recipe(publisher, root / "conanfile.py", commit=True)
    context = rtl.BuildContext(eda_vendor="custom")
    local = rtl.source_list(publisher, recipe, target="verif", context=context)
    assert [file.name for file in local.files] == ["7t.sv", "custom.sv"]
    first = recipe.publish(publisher)
    first = publisher.get_result(first.ref, ref)

    profile.write_text(initial_profile + "\n[options]\nip.cells/*:tracks=9\n")
    local = rtl.source_list(publisher, recipe, target="verif", context=context)
    assert [file.name for file in local.files] == ["9t.sv", "custom.sv"]
    assert recipe.publish(publisher).ref == first.ref
    second = publisher.get_result(first.ref, ref)
    assert first.binary_ref is not None
    assert second.binary_ref is not None and second.binary_ref != first.binary_ref
    assert first.file_names == second.file_names == ()

    profile.write_text(initial_profile)
    consumer = tmp_path / "consumer"
    path = write_rtl_recipe(
        consumer,
        Ref("ip.top/1.0"),
        '    requires_packages = ("ip.cells/1.0",)\n'
        '    default_options = {"ip.cells/*:tracks": "9"}\n',
    )
    (consumer / "top.sv").write_text("module top; endmodule")
    (consumer / "sources.yaml").write_text(
        "filesets: {rtl: {add: [top.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
    )
    project = locked_recipe(publisher, path)
    for vendor, model in (("custom", "custom.sv"), ("other", "other.sv")):
        sources = rtl.source_list(
            publisher, project, target="verif", context=rtl.BuildContext(eda_vendor=vendor)
        )
        assert [file.name for file in sources.files] == ["9t.sv", model, "top.sv"]
    generic = rtl.source_list(
        publisher, project, target="verif", context=rtl.BuildContext(eda_vendor="generic")
    )
    assert [file.name for file in generic.files] == ["9t.sv", "top.sv"]
    with pytest.raises(InvalidPackage, match=r"eda_vendor.*is missing"):
        rtl.source_list(publisher, project, target="verif")
    with pytest.raises(InvalidPackage, match=r"eda_vendor.*has no case"):
        rtl.source_list(
            publisher, project, target="verif", context=rtl.BuildContext(eda_vendor="unsupported")
        )


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (None, ("leaf_fpga.sv", "mid_verify.sv", "top.sv", "tb_top.sv")),
        ("lint", ("leaf_fpga.sv", "mid_verify.sv", "top.sv")),
        ("synth", ("leaf_synth.sv", "mid_synth.sv", "top.sv")),
        ("fpga", ("leaf_fpga.sv", "mid_fpga.sv", "top.sv")),
        ("verif", ("leaf_verify.sv", "mid_verify.sv", "top.sv")),
        ("sim", ("leaf_verify.sv", "mid_verify.sv", "top.sv", "tb_top.sv")),
    ],
)
def test_usage_propagates_through_transitive_rtl_dependencies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str | None, expected: tuple[str, ...]
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    for name, requirements in (("leaf", ""), ("mid", '    requires_packages = ("ip.leaf/1.0",)\n')):
        root = tmp_path / name
        write_rtl_recipe(root, Ref(f"ip.{name}/1.0"), requirements)
        write_files(
            root,
            {
                "sources.yaml": f"""\
filesets:
  rtl: {{add: [{name}_synth.sv]}}
  fpga: {{add: [{name}_fpga.sv]}}
  verif: {{add: [{name}_verify.sv]}}
targets:
  synth: {{filesets: [rtl]}}
  fpga: {{filesets: [fpga]}}
""",
                f"{name}_synth.sv": f"module {name}; endmodule",
                f"{name}_fpga.sv": f"module {name}; endmodule",
                f"{name}_verify.sv": f"module {name}; endmodule",
                f"tb/tb_{name}.sv": f"module tb_{name}; endmodule",
            },
        )
        with (root / "sources.yaml").open("a") as manifest:
            if name == "mid":
                # The intermediate package has no verif target. Its fallback
                # supplies its own files while the leaf still receives verif.
                manifest.write("  default: {filesets: [verif]}\n")
                manifest.write(
                    "  board: {filesets: [verif], dependency_targets: {ip.leaf: fpga}}\n"
                )
            else:
                manifest.write("  verif: {filesets: [verif]}\n")
                manifest.write("  lint: {filesets: [fpga]}\n")
        workspace.add(root)
    monkeypatch.chdir(workspace.path.parent)
    root = tmp_path / "top"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires_packages = ("ip.mid/1.0",)\n')
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [top.sv]}
  testbench: {add: [tb]}
targets:
  default:
    defines: [TEST]
    filesets: [rtl, testbench]
    dependency_targets: {ip.mid: board}
  lint: {filesets: [rtl]}
  synth: {filesets: [rtl]}
  fpga: {filesets: [rtl]}
  sim: {filesets: [rtl, testbench]}
  verif: {filesets: [rtl]}
""",
            "top.sv": "module top; endmodule",
            "tb/tb_top.sv": "module tb_top; endmodule",
        },
    )
    sources = rtl.source_list(catalog, locked_recipe(catalog, path), target=mode)
    assert tuple(path.name for path in sources.files) == expected
    if mode is None:
        assert sources.target == "default"
        assert sources.defines == ("TEST",)
        assert sources.tops == ("tb_top",)


@pytest.fixture
def shared_rtl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Catalog, Path]:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    leaf = tmp_path / "leaf"
    write_rtl_recipe(leaf, Ref("ip.leaf/1.0"))
    write_files(
        leaf,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [base.sv]}
  board: {add: [board.sv]}
targets:
  default: {filesets: [rtl]}
  fpga: {filesets: [board]}
""",
            "base.sv": "module leaf; endmodule\n",
            "board.sv": "module leaf; endmodule\n",
        },
    )
    workspace.add(leaf)
    for name in ("left", "right"):
        project = tmp_path / name
        write_rtl_recipe(
            project, Ref(f"ip.{name}/1.0"), '    requires_packages = ("ip.leaf/1.0",)\n'
        )
        workspace.add(project)
    monkeypatch.chdir(workspace.path.parent)
    return catalog, tmp_path / "root"


@pytest.mark.parametrize("direct", [True, False])
def test_explicit_root_target_overrides_shared_requests(
    shared_rtl: tuple[Catalog, Path], caplog: pytest.LogCaptureFixture, *, direct: bool
) -> None:
    catalog, root = shared_rtl
    deps: tuple[str, ...] = ("ip.left/1.0", "ip.right/1.0")
    if direct:
        deps += ("ip.leaf/1.0",)
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), f"    requires_packages = {deps!r}\n")
    (root.parent / "left/sources.yaml").write_text(
        "targets: {synth: {dependency_targets: {ip.leaf: custom}}}\n"
    )
    (root / "sources.yaml").write_text("targets: {synth: {dependency_targets: {ip.leaf: fpga}}}\n")
    reports = root / "reports"
    config = VectraConfig.model_validate(
        {
            "reports": {
                "directory": reports,
                "single_unit": True,
                "compile_inputs": True,
                "dependency_tree": True,
            }
        }
    )
    inputs = rtl.source_list(catalog, locked_recipe(catalog, path), target="synth", config=config)
    assert inputs.files == (root.parent / "leaf/board.sv",)
    assert "selects RTL target 'fpga' for ip.leaf/1.0" in caplog.text
    for name in ("compile-inputs", "dependency-tree", "single-unit"):
        data = yaml.safe_load((reports / f"{name}.yaml").read_text())
        assert sorted(data["target_overrides"], key=lambda item: item["requested_by"]) == [
            {
                "component": "ip.leaf/1.0",
                "requested_by": parent,
                "requested": target,
                "root_target": "fpga",
                "selected": "fpga",
            }
            for parent, target in (("ip.left/1.0", "custom"), ("ip.right/1.0", "synth"))
        ]


def test_root_override_is_scoped_to_selected_target_and_preserves_fallback(
    shared_rtl: tuple[Catalog, Path], caplog: pytest.LogCaptureFixture
) -> None:
    catalog, root = shared_rtl
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires_packages = ("ip.left/1.0",)\n')
    (root / "sources.yaml").write_text("""\
targets:
  synth: {}
  custom: {dependency_targets: {ip.left: synth, ip.leaf: verif}}
  board: {dependency_targets: {ip.left: fpga}}
""")
    recipe = locked_recipe(catalog, path)
    ordinary = rtl.source_list(catalog, recipe, target="synth")
    assert ordinary.files == (root.parent / "leaf/base.sv",)
    board = rtl.source_list(catalog, recipe, target="board")
    assert board.files == (root.parent / "leaf/board.sv",)
    assert "selects RTL target" not in caplog.text
    fallback = rtl.source_list(catalog, recipe, target="custom")
    assert fallback.files == ordinary.files
    assert "selects RTL target 'verif' for ip.leaf/1.0 (selected 'default')" in caplog.text


@pytest.mark.parametrize(
    ("rule", "message"),
    [
        ("{ip.unknown: fpga}", "Unknown RTL dependencies"),
        ("{ip.leaf: unknown}", "Unknown RTL target 'unknown'"),
        ("true", "valid dictionary"),
    ],
)
def test_invalid_root_dependency_target(
    shared_rtl: tuple[Catalog, Path], rule: str, message: str
) -> None:
    catalog, root = shared_rtl
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires_packages = ("ip.left/1.0",)\n')
    (root / "sources.yaml").write_text(f"targets:\n  synth:\n    dependency_targets: {rule}\n")
    with pytest.raises(InvalidPackage, match=message):
        rtl.source_list(catalog, locked_recipe(catalog, path), target="synth")


def test_declared_targets_have_independent_settings() -> None:
    manifest = SourcesManifest.model_validate(
        {
            "filesets": {"rtl": {}, "models": {}},
            "targets": {
                "default": {
                    "filesets": ["rtl"],
                    "defines": ["BASE"],
                    "tops": ["chip"],
                    "dependency_targets": {"ip.core": "verif"},
                },
                "sim": {"filesets": ["models"]},
                "custom": {},
            },
        }
    )
    sim = manifest.select("sim")
    assert sim.filesets == ("models",)
    assert sim.definition.defines == []
    assert sim.definition.tops is None
    assert sim.definition.dependency_targets == {}
    assert sim.dependency_default == "verif"
    assert manifest.select("custom").filesets == ()

    fallback = manifest.select("verif")
    assert fallback.name == "default"
    assert fallback.filesets == ("rtl",)
    assert fallback.definition.defines == ["BASE"]
    assert fallback.dependency_default == "verif"


def test_rejects_target_inheritance(tmp_path: Path) -> None:
    (tmp_path / "sources.yaml").write_text("targets: {board: {extends: default}}\n")
    with pytest.raises(InvalidPackage, match=r"extends.*\n.*Extra inputs"):
        SourcesManifest.load(tmp_path)


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ("ip.leaf: unknown", "Unknown RTL target 'unknown'"),
        ("ip.missing: synth", "Unknown direct RTL dependencies of ip.left/1.0: ip.missing"),
        ("ip.leaf: fpga", r"Conflicting RTL targets for ip.leaf/1.0:.*requests"),
    ],
)
def test_dependency_target_selection_diagnoses_invalid_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, override: str, message: str
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    for package in ("leaf", "left", "right"):
        root = tmp_path / package
        requirements = "" if package == "leaf" else '    requires_packages = ("ip.leaf/1.0",)\n'
        write_rtl_recipe(root, Ref(f"ip.{package}/1.0"), requirements)
        if package != "leaf":
            # Keep both incoming requests equal for the unknown-target case.
            selection = override if package == "left" or "unknown" in override else ""
            if selection:
                (root / "sources.yaml").write_text(
                    f"targets: {{synth: {{dependency_targets: {{{selection}}}}}}}\n"
                )
        workspace.add(root)
    monkeypatch.chdir(workspace.path.parent)
    path = write_rtl_recipe(
        tmp_path / "consumer",
        Ref("ip.top/1.0"),
        '    requires_packages = ("ip.left/1.0", "ip.right/1.0")\n',
    )
    with pytest.raises(InvalidPackage, match=message):
        rtl.source_list(catalog, locked_recipe(catalog, path), target="synth")


@pytest.mark.parametrize("library", ["vendor", "vendor/cell.sv"])
@pytest.mark.parametrize("compile_cell", [False, True])
def test_library_filenames_can_overlap_without_changing_inputs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, library: str, *, compile_cell: bool
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path, Ref("ip.cells/1.0"))
    compiled = ("design/cell.sv", "design/cell.v") if compile_cell else ("design/cell.v",)
    write_files(
        tmp_path,
        {
            "sources.yaml": f"""\
filesets:
  rtl:
    add: [{", ".join(compiled)}]
    vlibs: [design, design/cell.sv]
  models:
    vlibs: [{library}]
targets:
  synth: {{filesets: [rtl]}}
  verif: {{filesets: [rtl, models]}}
""",
            "design/cell.sv": "module std_cell; endmodule\n",
            "design/cell.v": "module verilog_cell; endmodule\n",
            "design/nested/cell.sv": "module nested_cell; endmodule\n",
            "vendor/cell.sv": "module vendor_cell; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    expected = tuple(tmp_path / name for name in compiled)
    assert rtl.source_list(catalog, recipe, target="synth").files == expected
    assert caplog.messages == []

    sources = rtl.source_list(catalog, recipe, target="verif")
    assert sources.files == expected
    assert sources.vlibs == (
        tmp_path / "design",
        tmp_path / "design/cell.sv",
        tmp_path / library,
    )
    assert caplog.messages == []


def test_rejects_conflicting_options_in_a_conan_diamond(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    library = tmp_path / "cells"
    write_rtl_recipe(
        library,
        Ref("ip.cells/1.0"),
        '    options = {"tracks": ["7", "9"]}\n    default_options = {"tracks": "7"}\n',
    )
    workspace.add(library)
    for package, tracks in (("axi", "7"), ("wishbone", "9")):
        root = tmp_path / package
        write_rtl_recipe(
            root,
            Ref(f"ip.{package}/1.0"),
            '    requires_packages = ("ip.cells/1.0",)\n'
            f'    default_options = {{"ip.cells/*:tracks": "{tracks}"}}\n',
        )
        workspace.add(root)
    monkeypatch.chdir(workspace.path.parent)
    path = write_rtl_recipe(
        tmp_path / "consumer",
        Ref("ip.top/1.0"),
        '    requires_packages = ("ip.axi/1.0", "ip.wishbone/1.0")\n',
    )
    recipe = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match=r"Incompatible Conan options for ip\.cells.*tracks"):
        rtl.source_list(catalog, recipe, target="synth")


@pytest.mark.parametrize("narrow", [False, True])
def test_generation_accepts_top_parameters_supplied_by_the_tool(
    tmp_path: Path, *, narrow: bool
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.fifo/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {default: {filesets: [rtl], tops: [fifo]}}\n",
            "fifo.sv": "module fifo #(parameter int WIDTH)(input [WIDTH-1:0] d); endmodule\n",
            "unused.sv": "module unused; endmodule\n",
        },
    )
    config = VectraConfig.model_validate({"narrow": narrow})
    inputs = rtl.source_list(catalog, locked_recipe(catalog, path), config=config)
    assert inputs.tops == ("fifo",)
    assert len(inputs.files) == 2
    with pytest.raises(InvalidPackage, match=r"Cannot elaborate RTL top 'fifo'.*parameters"):
        validate_single_unit(inputs)


@pytest.mark.parametrize(
    "reports",
    [(), ("compile_inputs",), ("dependency_tree",), ("compile_inputs", "dependency_tree")],
)
def test_macro_benches_share_preprocessing_and_ordering(
    tmp_path: Path, reports: tuple[str, ...]
) -> None:
    from pyslang.driver import Driver

    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.benches/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [.]}}\n"
            "targets: {sim: {filesets: [rtl], tops: [one, two]}}\n",
            "bench.sv": "`define TB(name) module name; endmodule\n`TB(one)\n`TB(two)\n",
            "lib.sv": "package lib; endpackage\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, RtlRecipe)
    config = VectraConfig.model_validate(
        {"reports": {"directory": tmp_path, **dict.fromkeys(reports, True)}}
    )
    with patch("pyslang.driver.Driver", wraps=Driver) as driver:
        benches = rtl.testbench_sources(catalog, recipe, config=config)
    assert driver.call_count == 1
    assert tuple(benches) == ("one", "two")
    for top, inputs in benches.items():
        assert inputs.tops == (top,)
        assert inputs.files == (root / "lib.sv", root / "bench.sv")
        assert not validate_single_unit(inputs).diagnostics
        directory = tmp_path / f"tb-{top}"
        if "compile_inputs" in reports:
            snapshot = yaml.safe_load((directory / "compile-inputs.yaml").read_text())
            assert snapshot["tops"] == [top]
            assert snapshot["files"] == list(map(str, inputs.files))
        if "dependency_tree" in reports:
            tree = yaml.safe_load((directory / "dependency-tree.yaml").read_text())
            assert tree["root"] == "ip.benches/1.0"


def test_active_tops_belong_to_their_own_workspace_components(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    dependency = tmp_path / "dependency"
    write_rtl_recipe(dependency, Ref("ip.lib/1.0"))
    write_files(
        dependency,
        {
            "sources.yaml": "filesets: {rtl: {add: [lib.sv]}}\n"
            "targets: {default: {filesets: [rtl], tops: [helper]}}\n",
            "lib.sv": "`ifdef ENABLE\n"
            "`define MAKE(name) module name; endmodule\n`MAKE(helper)\n`endif\n",
        },
    )
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires_packages = ("ip.lib/1.0",)\n')
    manifest = (
        "filesets: {rtl: {add: [top.sv]}}\n"
        "targets: {default: {filesets: [rtl], defines: [ENABLE]}}\n"
    )
    write_files(
        root, {"sources.yaml": manifest, "top.sv": "module main; helper inst(); endmodule\n"}
    )
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    workspace.add(dependency)
    monkeypatch.chdir(workspace.path.parent)
    recipe = locked_recipe(catalog, path)
    inputs = rtl.source_list(catalog, recipe, "main")
    assert not validate_single_unit(inputs).diagnostics
    with pytest.raises(InvalidPackage, match=r"No RTL declarations for 'helper'.*ip\.top"):
        validate_single_unit(replace(inputs, tops=("helper",)))
    (root / "sources.yaml").write_text(
        manifest.replace("top.sv", f"top.sv, {dependency / 'lib.sv'}")
    )
    assert rtl.source_list(catalog, recipe, "helper").tops == ("helper",)
    (root / "sources.yaml").write_text(manifest.replace("ENABLE", "OFFLINE"))
    with pytest.raises(InvalidPackage, match=r"No RTL declarations for 'helper'.*ip\.lib"):
        rtl.source_list(catalog, recipe)


@pytest.mark.parametrize("invalid", ["tb_*", "[' ']", "[42]"])
def test_invalid_testbench_patterns_in_sources_manifest(tmp_path: Path, invalid: str) -> None:
    (tmp_path / "sources.yaml").write_text(f"testbench_patterns: {invalid}\n")
    with pytest.raises(InvalidPackage, match="testbench_patterns"):
        SourcesManifest.load(tmp_path)
