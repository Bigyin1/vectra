"""Explicit header roots, per-file metadata and target composition."""

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml  # type: ignore[import-untyped]

from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.catalog import Catalog
from vectra._internal.packages.records import Ref
from vectra._internal.rtl.formats import as_yaml, file_list
from vectra._internal.rtl.inputs import source_list
from vectra._internal.rtl.sources.manifest import SourcesManifest
from vectra._internal.rtl.tools.edam import to_edam
from vectra._internal.rtl.tools.slang import run_slang
from vectra.testing.configuration import configured_home

_MANIFEST = """\
filesets:
  rtl: {files: ["rtl/*.sv"], incdirs: [manual]}
targets:
  synth:
    filesets: [rtl]
    tops: [top]
"""


@pytest.mark.parametrize("use_cwd", [False, True])
def test_tool_workdir_precedes_explicit_then_derived_include_paths(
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
            "sources.yaml": _MANIFEST.replace(
                '["rtl/*.sv"]', '["rtl/*.sv", {"**/*.svh": {is_include_file: true}}]'
            ),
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
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = locked_recipe(catalog, path)
    inputs = source_list(catalog, recipe)
    assert inputs.incdirs == (root / "manual", root / "aaa", root / "rtl")
    assert run_slang(inputs)


def test_tool_workdir_controls_nested_includes(tmp_path: Path) -> None:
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
    (root / "sources.yaml").write_text(
        _MANIFEST + f'    tools:\n      slang:\n        tool_cwd: "{work}"\n'
    )
    inputs = source_list(catalog, locked_recipe(catalog, path))
    assert inputs.incdirs == (root / "manual",)
    assert run_slang(inputs)


def test_header_and_source_attributes(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "design"
    path = write_rtl_recipe(root, Ref("ip.test/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  headers:
    is_include_file: true
    files:
      - "include/**/*.svh": {include_path: include}
      - "other/**/*.h"
    exclude: [other/drop]
  rtl:
    file_type: systemVerilogSource
    files:
      - chip.v
      - legacy.v: {file_type: verilogSource}
      - pkg.svh
      - local/defs.vh: {is_include_file: true}
    incdirs: [vendor]
targets:
  export: [headers, rtl]
""",
            "include/bus/axi.svh": "`define AXI 1\n",
            "other/sub/local.h": "",
            "other/drop/private.h": "",
            "local/defs.vh": "",
            "pkg.svh": "package pkg; endpackage\n",
            "vendor/sdk.svh": "",
            "chip.v": '`include "bus/axi.svh"\nmodule chip; endmodule\n',
            "legacy.v": "module legacy; endmodule\n",
        },
    )
    recipe = locked_recipe(catalog, path)
    with patch("vectra._internal.rtl.sources.paths.scandir", side_effect=AssertionError):
        sources = source_list(catalog, recipe, "chip")
    assert sources.incdirs == tuple(
        root / name for name in ("include", "other/sub", "vendor", "local")
    )
    assert sources.files == (root / "pkg.svh", root / "chip.v", root / "legacy.v")
    assert sources.package_files == (root / "pkg.svh",)
    assert run_slang(sources)
    assert "axi.svh" not in file_list(sources)
    assert f"+incdir+{root}/include" in file_list(sources)
    assert yaml.safe_load(as_yaml(sources))["file_types"][str(root / "legacy.v")] == "verilogSource"
    assert [item["file_type"] for item in to_edam(sources, top="chip")["files"]] == [
        "systemVerilogSource",
        "systemVerilogSource",
        "verilogSource",
    ]


def test_header_directory_with_explicit_compiled_exception(tmp_path: Path) -> None:
    root = tmp_path / "ip"
    path = write_rtl_recipe(root, Ref("ip.test/1.0"))
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  headers:
    is_include_file: true
    include_path: include
    files:
      - include
      - generated.rtl: {is_include_file: false, file_type: systemVerilogSource}
  unused:
    is_include_file: true
    files: [unused]
    exclude: [unused]
    include_path: unused
targets:
  export: [headers, unused]
""",
            "generated.rtl": "module top; endmodule\n",
            "include/sub/config.svh": "",
            "include/sub/other.sv": "",
            "unused/detail.h": "",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "conan"))
    sources = source_list(catalog, locked_recipe(catalog, path))
    assert sources.incdirs == (root / "include",)
    assert sources.files == (root / "generated.rtl",)
    assert to_edam(sources, top="top")["files"][0]["file_type"] == "systemVerilogSource"


def test_target_merges_and_selectors(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "design"
    path = write_rtl_recipe(
        root,
        Ref("ip.test/1.0"),
        '    options = {"ecc": [True, False]}\n    default_options = {"ecc": True}\n',
    )
    write_files(
        root,
        {
            "sources.yaml": """\
filesets: {rtl: [core.v], checks: [check.sv], tb: [tb.sv], vendor: [models.sv]}
targets:
  export: &design
    filesets: [rtl]
    defines: [BASE]
  verify: &verify
    <<: *design
    filesets_append: [checks]
    defines_append: [CHECK]
    tops: [first]
  sim:
    <<: *verify
    filesets_append: [tb]
    tops_append: [second]
    defines_append: [SIM]
    select:
      flags.eda_vendor:
        cadence: {filesets: [vendor]}
        default: {}
      options.ecc:
        "True": {defines: [ECC]}
        "False": {}
""",
            "core.v": "",
            "check.sv": "",
            "tb.sv": "",
            "models.sv": "",
        },
    )
    recipe = locked_recipe(catalog, path)
    base = source_list(catalog, recipe, target="export")
    assert base.files == (root / "core.v",)
    assert base.defines == ("BASE",)
    assert not base.tops
    sim = source_list(catalog, recipe, target="sim", flags={"eda_vendor": "cadence"})
    assert [p.name for p in sim.files] == ["core.v", "check.sv", "tb.sv", "models.sv"]
    assert sim.tops == ("first", "second")
    assert sim.defines == ("BASE", "CHECK", "SIM", "ECC")
    assert source_list(catalog, recipe, target="sim").files == sim.files[:-1]


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        ("auto_incdirs: true\ntargets: {sim: {}}", "auto_incdirs"),
        ("targets: {sim: {filesets_append: bad}}", "must be lists"),
        (
            "targets: {sim: {select: {flags.target: {sim: {filesets: [bad]}}}}}",
            "Unknown File Sets",
        ),
        ("filesets: {rtl: [{a.v: {}, b.v: {}}]}\ntargets: {sim: [rtl]}", "at most 1"),
        ("filesets: {rtl: {file_type: 'bad type'}}\ntargets: {sim: [rtl]}", "file_type"),
    ],
)
def test_bad_sources(tmp_path: Path, manifest: str, message: str) -> None:
    (tmp_path / "sources.yaml").write_text(manifest)
    with pytest.raises(InvalidPackage, match=message):
        SourcesManifest.load(tmp_path)


def test_only_hdl_files_are_reordered_and_checked(tmp_path: Path) -> None:
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.mix/1.0"), "    pkg_types = ('scripts',)\n")
    write_files(
        root,
        {
            "sources.yaml": """\
filesets:
  mixed:
    files:
      - top.sv
      - run.tcl: {file_type: tclSource}
      - types.sv
      - scripts: {file_type: privateScript}
targets:
  sim: {filesets: [mixed], tops: [top], defines: [SIM]}
""",
            "top.sv": "module top; import types::*; endmodule",
            "run.tcl": "package fake; endpackage",
            "types.sv": "package types; endpackage",
            "scripts/check.py": "print('check')",
        },
    )
    catalog = Catalog(configured_home(tmp_path / "home"))
    sources = source_list(catalog, locked_recipe(catalog, path))
    assert [f.name for f in sources.files] == ["types.sv", "run.tcl", "top.sv", "check.py"]
    assert sources.package_files == (root / "types.sv",)
    scripts = sources.select_types("privateScript", "tclSource")
    assert scripts.files == (root / "run.tcl", root / "scripts/check.py")
    assert not scripts.defines and not scripts.tops
    assert [f["file_type"] for f in to_edam(sources, top="top")["files"]] == [
        "systemVerilogSource",
        "tclSource",
        "systemVerilogSource",
        "privateScript",
    ]
    assert run_slang(sources)
