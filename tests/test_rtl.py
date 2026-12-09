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
from vectra.api.errors import CatalogError, InvalidPackage, NotFound
from vectra.api.recipes import PackageRecipe, RtlRecipe
from vectra.api.records import JSON, ComponentKind, Record, Ref
from vectra.api.rtl import RtlMetadata, RtlPackage, source_list
from vectra.api.rtl import testbench_sources as resolve_benches
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home


@pytest.mark.parametrize(
    ("ref", "has_source"),
    [("ip.cpu/1.0", False), ("ip.cpu.dft.output/1.0", True)],
)
def test_rtl_package_rejects_non_rtl_records(ref: str, has_source: bool) -> None:
    with pytest.raises(InvalidPackage, match="is not an RTL source package"):
        RtlPackage(Record(Ref(ref), has_source=has_source))


@pytest.mark.parametrize(
    "data",
    [
        {"top": ""},
        {"release_target": 123},
        {"sim_target": ""},
        {"target": "synth"},
        {"variant": "debug"},
        None,
    ],
)
def test_published_rtl_metadata_rejects_malformed_fields(data: JSON) -> None:
    record = Record(Ref("ip.cpu/1.0"), {"rtl": data}, has_source=True)
    with pytest.raises(InvalidPackage, match="RTL"):
        RtlPackage(record)


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        ("targets: {synth: {tops: [macro]}}\n", "release_target"),
        ("release_target: synth\ntargets: {synth: {}}\n", "exactly one"),
        ("release_target: synth\ntargets: {synth: {tops: [a, b]}}\n", "exactly one"),
        ("release_target: synth\ntargets: {synth: {tops: ['   ']}}\n", r"synth\.tops\.0"),
    ],
)
def test_rtl_recipe_validates_its_macro_top(tmp_path: Path, manifest: str, message: str) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(
        tmp_path, Ref("ip.dev/1.0"), "    component_kind = ComponentKind.HARD_MACRO\n"
    )
    (tmp_path / "sources.yaml").write_text(manifest)
    with pytest.raises(CatalogError, match=message):
        catalog.read_recipe(path)


def test_rtl_recipe_reserves_generated_payload(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    ref = Ref("ip.dev/1.0")
    (tmp_path / "sources.yaml").write_text("targets: {other: {sources: [other.sv]}}\n")
    path = write_rtl_recipe(tmp_path, ref)
    recipe = catalog.read_recipe(path)
    payload: JSON = {"rtl": {"release_target": "other"}}
    with pytest.raises(InvalidPackage, match="reserves the 'rtl' payload field"):
        recipe.publish(catalog, payload=payload)

    write_rtl_recipe(tmp_path, ref, f"    payload = {payload!r}\n")
    with pytest.raises(CatalogError, match="reserves the 'rtl' payload field"):
        catalog.read_recipe(path)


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
sources: [rtl]
release_target: production
sim_target: sim
targets:
  production:
    defines: [MACRO_RELEASE]
    tops: [macro]
  sim:
    sources: [tb.sv]
    tops: [macro_tb]
""",
            "rtl/macro_impl.sv": "module macro; endmodule\n",
            "tb.sv": "module macro_tb; endmodule\n",
        },
    )
    git_upstream(macro, tmp_path / "macro.git")
    recipe = locked_recipe(catalog, macro / "conanfile.py", commit=True)
    assert isinstance(recipe, RtlRecipe)
    assert source_list(catalog, recipe).tops == ("macro",)
    local = source_list(catalog, recipe, target="sim")
    assert local.tops == ("macro_tb",) and local.files == (macro / "tb.sv",)
    assert resolve_benches(catalog, recipe)["macro_tb"].files == (macro / "tb.sv",)
    published = recipe.publish(catalog)
    rtl = RtlPackage(catalog.info(published.ref))
    assert rtl.ref == published.ref and rtl.source is None
    assert rtl.component_kind is ComponentKind.HARD_MACRO
    assert rtl.metadata == RtlMetadata(top="macro", release_target="production", sim_target="sim")
    assert published.payload == {
        "stage": "rtl",
        "rtl": {"top": "macro", "release_target": "production", "sim_target": "sim"},
    }
    assert rtl.sources(catalog).files[0].name == "macro_impl.sv"
    with pytest.raises(InvalidPackage, match="fixes RTL target"):
        rtl.sources(catalog, target="sim")
    with pytest.raises(InvalidPackage, match="fixes RTL top"):
        rtl.sources(catalog, "other")
    assert RtlPackage(catalog.get_with_sources(published.ref)).source is not None

    consumer = tmp_path / "consumer"
    path = write_rtl_recipe(
        consumer, Ref("ip.soc/1.0"), '    requires_packages = ("ip.macro/1.0",)\n'
    )
    (consumer / "soc.sv").write_text("module soc; macro u_macro(); endmodule\n")
    project = locked_recipe(catalog, path)
    assert tuple(path.name for path in source_list(catalog, project, "soc").files) == (
        "macro_impl.sv",
        "soc.sv",
    )
    (consumer / "sources.yaml").write_text("sources: [.]\ntargets: {sim: {defines: [SIM]}}\n")
    selected = source_list(catalog, project, "soc", target="sim")
    assert tuple(path.name for path in selected.files) == ("macro_impl.sv", "soc.sv")
    assert selected.defines == ("MACRO_RELEASE", "SIM")

    (consumer / "sources.yaml").write_text(
        "release_target: synth\ntargets: {synth: {tops: [macro]}}\n"
    )
    with pytest.raises(InvalidPackage, match=r"No RTL declarations for 'macro'.*ip\.soc/1\.0"):
        source_list(catalog, project)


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
sources: [model.sv]
release_target: synth
targets:
  synth: {tops: [cpu]}
  sim: {sources: [test_model.sv]}
""",
        },
    )
    soft = git_repository(
        tmp_path / "soft",
        {
            "conanfile.py": rtl_recipe(Ref("ip.width/1.0")),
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
        consumer, Ref("ip.test/1.0"), '    requires_packages = ("ip.cpu/1.0", "ip.width/1.0")\n'
    )
    (consumer / "sources.yaml").write_text("sources: [.]\ntargets: {sim: {defines: [SIM]}}\n")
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
    for target, defines in ((None, ()), ("sim", ("SIM",))):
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
                "shared.sv": "module shared; endmodule\n",
            },
        )
    )
    macro = env.package(
        Ref("ip.macro.rtl.default/1.0"),
        sources={
            "sources.yaml": """\
defines: [MACRO_DETAIL]
release_target: synth
targets:
  synth: {tops: [macro]}
""",
            "macro.sv": "module macro; private priv(); shared common(); endmodule\n",
            "private.sv": "module private; endmodule\n",
        },
    )
    macro.component_kind = ComponentKind.HARD_MACRO
    macro.payload = {"rtl": {"top": "macro", "release_target": "synth"}}
    release = env.publish(macro, dependencies=(shared.ref,))
    consumer = tmp_path / "soc"
    dependencies = (str(release.ref), str(shared.ref))
    path = write_rtl_recipe(
        consumer, Ref("ip.soc/1.0"), f"    requires_packages = {dependencies!r}\n"
    )
    (consumer / "top.sv").write_text("module soc; macro m(); shared s(); endmodule\n")
    (consumer / "only_macro.sv").write_text("module only_macro; macro m(); endmodule\n")
    (consumer / "unrelated.sv").write_text("module unrelated; endmodule\n")
    return env, locked_recipe(env.catalog, path), release.ref


@pytest.mark.conan_remote
def test_source_list_cuts_macro_branches_and_keeps_shared_modules(
    macro_project: tuple[Sandbox, PackageRecipe, Ref],
) -> None:
    env, project, macro = macro_project
    reader = env.new_catalog()
    with patch.object(reader._client, "install", wraps=reader._client.install) as fetch:
        abstract = source_list(reader, project, "soc", exclude_macros=True)
    assert tuple(path.name for path in abstract.files) == (
        "shared.sv",
        "only_macro.sv",
        "top.sv",
        "unrelated.sv",
    )
    assert abstract.tops == ("soc",)
    assert not abstract.defines and abstract.macros == (macro,)
    assert not any(call.args[1].get(str(macro)) for call in fetch.call_args_list)

    other = source_list(reader, project, "unrelated", exclude_macros=True)
    assert other.files == abstract.files
    assert other.macros == abstract.macros
    assert other.tops == ("unrelated",)
    full = source_list(reader, project, "soc")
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
def test_macro_artifacts_follow_exact_rtl_lineage_and_download_only_selected_binary(
    macro_project: tuple[Sandbox, PackageRecipe, Ref],
) -> None:
    env, project, macro = macro_project
    synth = _publish_macro_result(
        env, Ref("ip.macro.be.netlist/1.0"), macro, (macro,), files={"heavy.v": "netlist"}
    )
    abstract = _publish_macro_result(
        env,
        Ref("ip.macro.be.lib-lef/1.0"),
        macro,
        (synth.ref,),
        files={"macro.lib": "lib", "macro.lef": "lef"},
    )
    env.publish(env.package(Ref("ip.macro.be.lib-lef/2.0"), files={"wrong.lef": "another version"}))
    reader = env.new_catalog()
    sources = source_list(reader, project, "only_macro", exclude_macros=True)
    with patch.object(reader._client, "run", wraps=reader._client.run) as commands:
        (selected,) = sources.macros
        artifact = reader.get_result(selected, abstract.ref.without_revision())
    downloads = [
        call.args[1]
        for call in commands.call_args_list
        if call.args[0] == "download" and "--only-recipe" not in call.args
    ]
    assert len(downloads) == 1 and downloads[0].startswith(f"{abstract.ref}:")
    assert artifact.ref == abstract.ref
    assert artifact.files["macro.lib"].read_text() == "lib"
    assert artifact.files["macro.lef"].read_text() == "lef"
    with pytest.raises(NotFound):
        reader.get_result(macro, Ref("ip.macro.be.gds/1.0"))


def _publish_macro_result(
    env: Sandbox, ref: Ref, primary: Ref, dependencies: tuple[Ref, ...], *, files: dict[str, str]
) -> Record:
    result = env.package(ref, files=files)
    result.primary_ref = primary
    result.component_kind = ComponentKind.HARD_MACRO
    return env.publish(result, dependencies=dependencies)
