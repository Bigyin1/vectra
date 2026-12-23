"""Generate RTL source lists from declarations and existing Conan dependencies."""

from pathlib import Path
from shutil import which
from subprocess import run
from unittest.mock import patch

import pytest

from tests.fixture_git import git_repository, git_upstream
from tests.helpers import locked_recipe, rtl_recipe, write_rtl_recipe
from tests.sandbox import Sandbox
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe, RtlRecipe
from vectra.api.records import ComponentKind, Ref
from vectra.api.rtl import source_list
from vectra.api.rtl import testbench_sources as resolve_benches
from vectra.testing import LocalServer


@pytest.mark.conan_remote
def test_published_rtl_source_lists_use_recipe_dependencies(
    catalog: Catalog, tmp_path: Path
) -> None:
    macro = git_repository(
        tmp_path / "macro",
        {
            "conanfile.py": rtl_recipe(
                Ref("ip.macro/1.0"), "    component_kind = ComponentKind.HARD_MACRO\n"
            ),
            "sources.yaml": """\
filesets: {rtl: {add: [rtl]}, testbench: {add: [tb.sv]}}
targets:
  default:
    filesets: [rtl]
    defines: [MACRO_RELEASE]
    tops: [macro]
  sim:
    filesets: [testbench]
    tops: [macro_tb]
""",
            "rtl/macro_impl.sv": "module macro; endmodule\n",
            "tb.sv": "module macro_tb; endmodule\n",
        },
    )
    git_upstream(macro, tmp_path / "macro.git")
    recipe = locked_recipe(catalog, macro / "conanfile.py", commit=True)
    assert isinstance(recipe, RtlRecipe)
    assert source_list(catalog, recipe, target="synth").tops == ("macro",)
    local = source_list(catalog, recipe, target="sim")
    assert local.tops == ("macro_tb",) and local.files == (macro / "tb.sv",)
    assert resolve_benches(catalog, recipe)["macro_tb"].files == (macro / "tb.sv",)
    published = recipe.publish(catalog)
    rtl = catalog.info(published.ref)
    assert rtl.ref == published.ref and rtl.source is None
    assert rtl.component_kind is ComponentKind.HARD_MACRO
    assert source_list(catalog, rtl.ref, target="synth").files[0].name == "macro_impl.sv"
    assert source_list(catalog, rtl.ref, "other", target="synth").tops == ("other",)
    assert catalog.get_with_sources(published.ref).source is not None

    consumer = tmp_path / "consumer"
    path = write_rtl_recipe(consumer, Ref("ip.soc/1.0"), '    requires = ("ip.macro/1.0",)\n')
    (consumer / "soc.sv").write_text("module soc; macro u_macro(); endmodule\n")
    (consumer / "sources.yaml").write_text(
        "filesets: {rtl: {add: [soc.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
    )
    project = locked_recipe(catalog, path)
    assert tuple(
        path.name for path in source_list(catalog, project, "soc", target="synth").files
    ) == (
        "macro_impl.sv",
        "soc.sv",
    )
    (consumer / "sources.yaml").write_text(
        "filesets: {rtl: {add: [.]}}\ntargets: {sim: {filesets: [rtl], defines: [SIM]}}\n"
    )
    selected = source_list(catalog, project, "soc", target="sim")
    assert tuple(path.name for path in selected.files) == ("macro_impl.sv", "soc.sv")
    assert selected.defines == ("MACRO_RELEASE", "SIM")

    (consumer / "sources.yaml").write_text(
        "filesets: {rtl: {add: [soc.sv]}}\ntargets: {synth: {filesets: [rtl], tops: [macro]}}\n"
    )
    assert source_list(catalog, project, target="synth").tops == ("macro",)


@pytest.mark.conan_remote
def test_macro_model_and_parameterized_soft_ip_under_consumer_mode_flags(
    catalog: Catalog, tmp_path: Path
) -> None:
    iverilog, vvp = which("iverilog"), which("vvp")
    if iverilog is None or vvp is None:
        pytest.skip("Icarus Verilog is required for the RTL check")

    macro = git_repository(
        tmp_path / "macro",
        {
            "conanfile.py": rtl_recipe(
                Ref("ip.cpu/1.0"),
                "    component_kind = ComponentKind.HARD_MACRO\n",
            ),
            "model.sv": "module cpu(output wire ready); assign ready = 1'b1; endmodule\n",
            "test_model.sv": "module cpu(output wire ready); assign ready = 1'b0; endmodule\n",
            "sources.yaml": """\
filesets: {rtl: {add: [model.sv]}, test-model: {add: [test_model.sv]}}
targets:
  default: {filesets: [rtl]}
  synth: {filesets: [rtl], tops: [cpu]}
  sim: {filesets: [test-model]}
""",
        },
    )
    soft = git_repository(
        tmp_path / "soft",
        {
            "conanfile.py": rtl_recipe(Ref("ip.width/1.0")),
            "sources.yaml": (
                "filesets: {rtl: {add: [width.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
            ),
            "width.sv": (
                "module width #(parameter WIDTH = 8)(output wire [7:0] bits);"
                "assign bits = WIDTH; endmodule\n"
            ),
        },
    )
    for project in (macro, soft):
        git_upstream(project, tmp_path / f"{project.name}.git")
        locked_recipe(catalog, project / "conanfile.py", commit=True).publish(catalog)

    consumer = tmp_path / "consumer"
    recipe_path = write_rtl_recipe(
        consumer, Ref("ip.test/1.0"), '    requires = ("ip.cpu/1.0", "ip.width/1.0")\n'
    )
    (consumer / "sources.yaml").write_text(
        """\
filesets: {rtl: {add: [.]}}
targets:
  synth: {filesets: [rtl]}
  sim: {filesets: [rtl], defines: [SIM]}
"""
    )
    (consumer / "tb.sv").write_text("""
module tb;
  wire ready;
  wire [7:0] bits_a, bits_b;
  cpu macro_model(ready);
  width #(.WIDTH(16)) a(bits_a);
  width #(.WIDTH(32)) b(bits_b);
  initial begin
    #1;
    if (ready !== 1 || bits_a !== 16 || bits_b !== 32)
      $fatal(1, "wrong macro behavior or instance parameters");
  end
endmodule
""")
    recipe = locked_recipe(catalog, recipe_path)
    executable = str(tmp_path / "simulation")
    for target, defines in (("synth", ()), ("sim", ("SIM",))):
        sources = source_list(catalog, recipe, "tb", target=target)
        assert sources.defines == defines
        flags = [f"-D{define}" for define in sources.defines]
        run(  # noqa: S603 - Execute the local simulator with fixture sources.
            [iverilog, "-g2012", "-s", "tb", "-o", executable, *flags, *map(str, sources.files)],
            check=True,
        )
        run([vvp, executable], check=True)  # noqa: S603 - Execute the compiled fixture.


@pytest.fixture
def macro_project(conan_server: LocalServer, tmp_path: Path) -> tuple[Sandbox, PackageRecipe, Ref]:
    env = Sandbox(conan_server, tmp_path / "sandbox")
    shared = env.publish(
        env.package(
            Ref("ip.shared/1.0"),
            sources={
                "sources.yaml": (
                    "filesets: {rtl: {add: [shared.sv]}}\ntargets: {default: {filesets: [rtl]}}\n"
                ),
                "shared.sv": "module shared; endmodule\n",
            },
        )
    )
    macro = env.package(
        Ref("ip.macro.rtl/1.0"),
        sources={
            "sources.yaml": """\
filesets: {rtl: {add: [macro.sv, private.sv]}}
targets:
  default: {filesets: [rtl]}
  synth: {filesets: [rtl], tops: [macro], defines: [MACRO_DETAIL]}
""",
            "macro.sv": "module macro; private priv(); shared common(); endmodule\n",
            "private.sv": "module private; endmodule\n",
        },
    )
    macro.component_kind = ComponentKind.HARD_MACRO
    macro.payload = {"rtl": {"top": "macro"}}
    release = env.publish(macro, dependencies=(shared.ref,))
    consumer = tmp_path / "soc"
    dependencies = (str(release.ref), str(shared.ref))
    path = write_rtl_recipe(consumer, Ref("ip.soc/1.0"), f"    requires = {dependencies!r}\n")
    (consumer / "top.sv").write_text("module soc; macro m(); shared s(); endmodule\n")
    (consumer / "only_macro.sv").write_text("module only_macro; macro m(); endmodule\n")
    (consumer / "unrelated.sv").write_text("module unrelated; endmodule\n")
    (consumer / "sources.yaml").write_text(
        "filesets: {rtl: {add: [.]}}\ntargets: {default: {filesets: [rtl]}}\n"
    )
    return env, locked_recipe(env.catalog, path), release.ref


@pytest.mark.conan_remote
def test_source_list_cuts_macro_branches_and_keeps_shared_modules(
    macro_project: tuple[Sandbox, PackageRecipe, Ref],
) -> None:
    env, project, macro = macro_project
    reader = env.new_catalog()
    with patch.object(reader._client, "install", wraps=reader._client.install) as fetch:
        abstract = source_list(reader, project, "soc", exclude_macros=True, target="synth")
    assert tuple(path.name for path in abstract.files) == (
        "shared.sv",
        "only_macro.sv",
        "top.sv",
        "unrelated.sv",
    )
    assert abstract.tops == ("soc",)
    assert not abstract.defines and abstract.macros == (macro,)
    assert not any(call.args[1].get(str(macro)) for call in fetch.call_args_list)

    other = source_list(reader, project, "unrelated", exclude_macros=True, target="synth")
    assert other.files == abstract.files
    assert other.macros == abstract.macros
    assert other.tops == ("unrelated",)
    full = source_list(reader, project, "soc", target="synth")
    assert tuple(path.name for path in full.files) == (
        "shared.sv",
        "macro.sv",
        "private.sv",
        "only_macro.sv",
        "top.sv",
        "unrelated.sv",
    )
    assert full.defines == ("MACRO_DETAIL",)


@pytest.mark.conan_remote
def test_root_target_does_not_restore_an_excluded_macro(
    macro_project: tuple[Sandbox, PackageRecipe, Ref], caplog: pytest.LogCaptureFixture
) -> None:
    env, project, macro = macro_project
    manifest = Path(project.recipe_folder) / "sources.yaml"
    manifest.write_text(
        "filesets: {rtl: {add: [.]}}\n"
        "targets:\n"
        "  default:\n"
        "    filesets: [rtl]\n"
        "    dependency_targets:\n"
        f"      {macro.package_name}: synth\n"
    )
    reader = env.new_catalog()
    physical = source_list(reader, project, "soc", exclude_macros=True)
    assert not physical.blackboxes
    assert "macro.sv" not in {file.name for file in physical.files}
    assert not physical.defines
    with pytest.raises(InvalidPackage, match=r"Conflicting RTL targets for ip\.shared"):
        source_list(reader, project, "soc")

    manifest.write_text(manifest.read_text() + "      ip.shared: default\n")
    full = source_list(reader, project, "soc")
    assert full.defines == ("MACRO_DETAIL",)
    assert "selects RTL target 'default' for ip.shared" in caplog.text
    assert "requested 'synth'" in caplog.text
