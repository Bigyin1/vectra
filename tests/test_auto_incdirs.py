"""Find header directories across RTL packages and preserve tool lookup order."""

import os
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml  # type: ignore[import-untyped]

from tests.fixture_git import git_repository, git_upstream, write_files
from tests.helpers import locked_recipe, rtl_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.config import VectraConfig
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import RtlRecipe
from vectra.api.records import Ref
from vectra.api.rtl import RtlPackage, source_list
from vectra.api.rtl import testbench_sources as resolve_benches
from vectra.api.single_unit import narrow_single_unit, validate_single_unit
from vectra.api.workspace import Workspace
from vectra.testing.configuration import configured_home

_AUTO = VectraConfig(auto_incdirs=True)
_MANIFEST = """\
filesets:
  rtl: {add: ["rtl/*.sv"], incdirs: [manual]}
targets:
  default: {filesets: [rtl], tops: [top]}
  sim: {filesets: [rtl], tops: [top]}
"""


def test_header_discovery_shares_tree_scans_but_refreshes_each_call(tmp_path: Path) -> None:
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  rtl: {add: [.], exclude: [skipped]}
  other: {add: [rtl, skipped]}
targets: {default: {filesets: [rtl], tops: [top]}}
""",
            "rtl/top.sv": "module top; endmodule\n",
            "skipped/spare.sv": "module unused; endmodule\n",
            "skipped/inc/header.svh": "",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    with patch("vectra._internal.rtl.manifest.scandir", wraps=os.scandir) as scans:
        result = source_list(catalog, recipe, config=_AUTO)
    assert result.files == (root / "rtl/top.sv",)
    assert result.incdirs == (root / "skipped/inc",)
    expected = [root, root / "rtl", root / "skipped", root / "skipped/inc"]
    assert sorted(call.args[0] for call in scans.call_args_list) == sorted(expected)
    write_files(root, {"new/new.h": ""})
    assert source_list(catalog, recipe, config=_AUTO).incdirs == (root / "new", *result.incdirs)


def test_guard_lookups_reuse_discovered_names_across_report_and_narrow(tmp_path: Path) -> None:
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": "filesets: {rtl: {add: [top.sv]}}\n"
            "targets: {default: {filesets: [rtl], tops: [top]}}\n",
            "top.sv": '`include "width.svh"\n`include "width.svh"\nmodule top; endmodule\n',
            "a/width.svh": "`ifndef W\n`define W 1\n`endif\n",
            "b/width.svh": "",
            **{f"other/{i}/unused.vh": "" for i in range(20)},
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    cfg = VectraConfig.model_validate(
        {
            "auto_incdirs": True,
            "narrow": True,
            "tool_cwd": tmp_path,
            "reports": {"single_unit": True, "directory": tmp_path},
        }
    )
    with patch.object(Path, "is_file", autospec=True, side_effect=Path.is_file) as probes:
        inputs = source_list(catalog, recipe, config=cfg)
    assert inputs.incdirs == (root / "a", root / "b")
    checks = [call.args[0] for call in probes.call_args_list if call.args[0].name == "width.svh"]
    assert checks == [tmp_path / "width.svh"]
    report = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert len(report["unused_incdirs"]) == 20


def test_discovery_scans_the_package_without_compiling_headers(tmp_path: Path) -> None:
    root = git_repository(
        tmp_path / "ip",
        {
            "sources.yaml": _MANIFEST,
            "rtl/top.sv": '`include "start.h"\nmodule top; logic [`W:0] data; endmodule\n',
            "manual/unrelated.svh": "",
            "board/nested/start.h": '`include "defs.vh"\n',
            "config/defs.vh": '`include "width.svh"\n',
            "types/width.svh": "`define W 7\n",
            "types/extra.svh": "",
            "misc/unused.h": "",
            "empty/info.txt": "",
            ".gitignore": "build/\n*.temp.vh\n",
        },
    )
    write_files(root, {"build/junk.svh": "", "tmp/d.temp.vh": "", ".git/internal.h": ""})
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    assert isinstance(recipe, RtlRecipe)
    manual = source_list(catalog, recipe)
    assert manual.incdirs == (root / "manual",)
    config_path = root / "vectra.yaml"
    config_path.write_text("auto_incdirs: true\nordering: none\n")
    inputs = source_list(catalog, recipe, config=VectraConfig.load(config_path))
    assert inputs.files == manual.files == (root / "rtl/top.sv",)
    assert inputs.incdirs == tuple(
        root / name for name in ("manual", "board/nested", "config", "misc", "types")
    )
    assert not validate_single_unit(inputs).diagnostics
    assert resolve_benches(catalog, recipe, config=_AUTO)["top"].incdirs == inputs.incdirs
    assert narrow_single_unit(inputs).incdirs == (
        root / "board/nested",
        root / "config",
        root / "types",
    )


@pytest.mark.parametrize("use_cwd", [False, True])
def test_auto_search_order_survives_narrowing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, use_cwd: bool
) -> None:
    work = tmp_path / "run"
    work.mkdir()
    monkeypatch.chdir(work)
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": _MANIFEST,
            "rtl/top.sv": '`include "pick.svh"\nmodule top; `PICK value; endmodule\n',
            "rtl/pick.svh": "`define PICK wrong_local_type\n",
            "manual/pick.svh": "`define PICK wrong_explicit_type\n"
            if use_cwd
            else "`define PICK logic\n",
            "aaa/pick.svh": "`define PICK wrong_discovered_type\n",
        },
    )
    if use_cwd:
        (work / "pick.svh").write_text("`define PICK logic\n")
    config = VectraConfig.model_validate(
        {
            "auto_incdirs": True,
            "narrow": True,
            "reports": {"single_unit": True, "directory": work},
        }
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    inputs = source_list(catalog, recipe, config=config)
    expected = work if use_cwd else root / "manual"
    report = yaml.safe_load((work / "single-unit.yaml").read_text())
    assert report["tool_cwd"] == str(work)
    assert report["includes"][0]["resolved"] == str(expected / "pick.svh")
    assert report["includes"][0]["local"] is False
    assert inputs.incdirs == (() if use_cwd else (expected,))
    monkeypatch.chdir(root)
    assert not validate_single_unit(inputs).diagnostics


def test_tool_workdir_controls_nested_includes_and_top_discovery(tmp_path: Path) -> None:
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": _MANIFEST,
            "rtl/top.sv": '`include "choose.h"\n',
            "rtl/choose.h": "module wrong; endmodule\n",
            "manual/choose.h": "module wrong; endmodule\n",
            "manual/body.vh": "module top; endmodule\n",
        },
    )
    work = tmp_path / "simulation"
    write_files(work, {"choose.h": '`include "body.vh"\n'})
    catalog = Catalog(configured_home(tmp_path / "conan"))
    config = VectraConfig(tool_cwd=work, narrow=True)
    inputs = source_list(catalog, locked_recipe(catalog, path), config=config)
    assert inputs.incdirs == (root / "manual",)
    assert not validate_single_unit(inputs).diagnostics


def test_narrow_retains_source_directory_for_a_local_header(tmp_path: Path) -> None:
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    write_files(
        root,
        {
            "sources.yaml": _MANIFEST,
            "rtl/top.sv": '`include "top.svh"\n',
            "rtl/top.svh": "module top; endmodule\n",
            "manual/unused.vh": "",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    with pytest.raises(InvalidPackage, match="No RTL declarations"):
        source_list(catalog, recipe)
    native = source_list(catalog, recipe, config=VectraConfig(tool_cwd=None))
    assert not validate_single_unit(native).diagnostics
    inputs = source_list(catalog, recipe, config=_AUTO)
    assert narrow_single_unit(inputs).incdirs == (root / "rtl",)


def test_discovery_in_workspace_keeps_all_explicit_paths_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    dep = tmp_path / "dep"
    write_rtl_recipe(dep, Ref("ip.lib/1.0"))
    write_files(
        dep,
        {
            "sources.yaml": "filesets: {rtl: {add: [lib.sv]}}\n"
            "targets: {default: {filesets: [rtl]}}\n",
            "lib.sv": '`include "dep.vh"\nmodule lib; endmodule\n',
            "bits/dep.vh": "`define ENABLED\n",
            "bits/type.h": "`define TYPE wrong_type\n",
        },
    )
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires_packages = ("ip.lib/1.0",)\n')
    write_files(
        root,
        {
            "sources.yaml": _MANIFEST,
            "rtl/top.sv": '`include "type.h"\nmodule top; `TYPE data; lib child(); endmodule\n',
            "manual/type.h": "`define TYPE logic\n",
            "aux/unused.h": "",
        },
    )
    workspace.add(dep)
    monkeypatch.chdir(workspace.path.parent)
    inputs = source_list(catalog, locked_recipe(catalog, path), config=_AUTO)
    assert inputs.incdirs == (root / "manual", dep / "bits", root / "aux")
    assert not validate_single_unit(inputs).diagnostics
    assert narrow_single_unit(inputs).incdirs == inputs.incdirs[:2]


@pytest.mark.parametrize("enabled", [False, True])
def test_dependency_can_override_discovery_without_affecting_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, enabled: bool
) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    workspace = Workspace(catalog, tmp_path / "workspace/conanws.yml")
    leaf, dep, root = (tmp_path / name for name in ("leaf", "dep", "top"))
    for package, child in ((leaf, None), (dep, leaf), (root, dep)):
        write_rtl_recipe(
            package,
            Ref(f"ip.{package.name}/1.0"),
            f'    requires_packages = ("ip.{child.name}/1.0",)\n' if child else "",
        )
        write_files(
            package,
            {
                "sources.yaml": "filesets: {rtl: {add: [unit.sv], incdirs: [manual]}}\n"
                "targets: {default: {filesets: [rtl]}}\n",
                "unit.sv": f"module {package.name}; endmodule\n",
                "manual/type.h": "",
                "extra/other.svh": "",
            },
        )
    write_files(leaf, {"vectra.yaml": "ordering: none\n"})
    write_files(dep, {"vectra.yaml": f"auto_incdirs: {enabled}\ntool_cwd: /does/not/exist\n"})
    workspace.add(leaf)
    workspace.add(dep)
    monkeypatch.chdir(workspace.path.parent)
    recipe = locked_recipe(catalog, root / "conanfile.py")
    config = VectraConfig.model_validate(
        {"auto_incdirs": not enabled, "reports": {"single_unit": True, "directory": tmp_path}}
    )
    with patch("vectra._internal.rtl.manifest.scandir", wraps=os.scandir) as scans:
        result = source_list(catalog, recipe, "top", config=config)
    expected = [dep] if enabled else [leaf, root]
    assert result.incdirs == (
        leaf / "manual",
        dep / "manual",
        root / "manual",
        *(p / "extra" for p in expected),
    )
    assert {call.args[0] for call in scans.call_args_list} == {
        directory for p in expected for directory in (p, p / "manual", p / "extra")
    }
    report = yaml.safe_load((tmp_path / "single-unit.yaml").read_text())
    assert report["auto_incdirs"] is not enabled
    assert report["auto_incdirs_overrides"] == {"ip.dep/1.0": enabled}
    (dep / "vectra.yaml").write_text("auto_incdirs: invalid\n")
    with pytest.raises(InvalidPackage, match=r"dep/vectra\.yaml(?s:.*)auto_incdirs"):
        source_list(catalog, recipe, "top", config=config)


@pytest.mark.conan_remote
def test_discovery_from_a_published_checkout(catalog: Catalog, tmp_path: Path) -> None:
    root = git_repository(
        tmp_path / "library",
        {
            "conanfile.py": rtl_recipe(Ref("ip.lib/1.0")),
            "sources.yaml": _MANIFEST,
            "rtl/top.sv": '`include "data.h"\nmodule top; `TYPE value; endmodule\n',
            "manual/spare.h": "",
            "platform/data.h": "`define TYPE int\n",
        },
    )
    git_upstream(root, tmp_path / "library.git")
    record = locked_recipe(catalog, root / "conanfile.py", commit=True).publish(catalog)
    inputs = RtlPackage(catalog.info(record.ref)).sources(catalog, config=_AUTO)
    assert inputs.incdirs[-1] == inputs.files[0].parent.parent / "platform"
    assert not validate_single_unit(inputs).diagnostics
    assert narrow_single_unit(inputs).incdirs == inputs.incdirs[-1:]
