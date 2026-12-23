"""Generate RTL source lists from declarations and existing Conan dependencies."""

from pathlib import Path
from shutil import which
from subprocess import run
from unittest.mock import patch

import pytest
from pydantic import JsonValue
from vectra_rtl import RtlMetadata, RtlResolver, RtlSources, source_list
from vectra_rtl import rtl as rtl_api
from vectra_rtl._internal.slang.pipeline import check_sources
from vectra_rtl.recipes import RtlRecipe

from tests.fixture_git import git_repository, git_upstream
from tests.helpers import locked_recipe, rtl_recipe, write_rtl_recipe
from tests.sandbox import Sandbox
from vectra._internal.packages.metadata import InterfaceData
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Record, Ref
from vectra.api.runtime import Context, Package
from vectra.testing import LocalServer
from vectra.testing.configuration import configured_home


def _fixed(package: Package) -> bool:
    return package.interface(RtlSources).metadata is not None


def _tops(package: Package) -> tuple[str, ...]:
    metadata = package.interface(RtlSources).metadata
    assert metadata and metadata.top
    return (metadata.top,)


_FILTER = RtlResolver(select=lambda item: not _fixed(item), stop_at=_fixed, blackboxes=_tops)


@pytest.mark.parametrize(
    ("ref", "has_source"),
    [("ip.cpu/1.0", False), ("ip.cpu.dft.output/1.0", True)],
)
def test_rtl_package_rejects_non_rtl_records(ref: str, has_source: bool) -> None:
    with pytest.raises(InvalidPackage, match=r"Missing interface vectra\.rtl"):
        RtlSources(Record(Ref(ref), has_source=has_source))


@pytest.mark.parametrize("data", [{"top": ""}, None])
def test_published_rtl_metadata_rejects_malformed_fields(data: JsonValue) -> None:
    record = Record(
        Ref("ip.cpu/1.0"),
        has_source=True,
        interfaces={
            "vectra.rtl": InterfaceData(
                version="1.0", metadata={"rtl_kind": "hard-macro", "rtl": data}
            )
        },
    )
    with pytest.raises(InvalidPackage, match="RTL"):
        RtlSources(record)


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        ("targets: {synth: {tops: [macro]}, fpga: {tops: [other]}}\n", "exactly one"),
        ("targets: {default: {tops: [macro]}, verif: {tops: [other]}}\n", "exactly one"),
        ("targets: {synth: {}}\n", "exactly one"),
        (
            "filesets: {tb: {}}\ntargets: {verif: {filesets: [tb], tops: {from: [tb]}}}",
            "exactly one",
        ),
        ("targets: {synth: {tops: [a, b]}}\n", "exactly one"),
    ],
)
def test_rtl_recipe_validates_its_macro_top(tmp_path: Path, manifest: str, message: str) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path, Ref("ip.dev/1.0"), "    fixed_top = True\n")
    (tmp_path / "sources.yaml").write_text(manifest)
    with pytest.raises(CatalogError, match=message):
        catalog.read_recipe(path)


@pytest.mark.conan_remote
def test_published_rtl_source_lists_use_recipe_dependencies(
    catalog: Catalog, tmp_path: Path
) -> None:
    macro = git_repository(
        tmp_path / "macro",
        {
            "conanfile.py": rtl_recipe(Ref("ip.macro/1.0"), "    fixed_top = True\n"),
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
    assert rtl_api.sources(catalog.prepare(recipe).context, target="synth").tops == ("macro",)
    with pytest.raises(InvalidPackage, match="Specify an RTL input"):
        rtl_api.sources(Context(ref=recipe.package_ref, _resolve=lambda: catalog.resolve(recipe)))
    local = source_list(catalog, recipe, target="sim")
    assert local.tops == ("macro_tb",) and local.files == (macro / "tb.sv",)
    published = catalog.prepare(recipe).publish()
    rtl = RtlSources(catalog.info(published.ref))
    assert rtl.ref == published.ref and rtl.source is None
    assert rtl.metadata == RtlMetadata(top="macro")
    assert published.interfaces["vectra.rtl"].version == "1.0"
    assert rtl.payload == {
        "rtl": {"top": "macro"},
    }
    assert rtl.sources(catalog, target="synth").files[0].name == "macro_impl.sv"
    assert rtl.sources(catalog, target="verif").tops == ("macro",)
    with pytest.raises(InvalidPackage, match="fixes RTL top"):
        rtl.sources(catalog, "other", target="synth")
    assert RtlSources(catalog.get(published.ref, with_sources=True)).source is not None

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
    inputs = source_list(catalog, project, target="synth")
    assert inputs.tops == ("macro",)
    assert check_sources(inputs).issues[0].code == "MissingTop"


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
                "    fixed_top = True\n",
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
        catalog.prepare(
            locked_recipe(catalog, project / "conanfile.py", commit=True), expected=Context
        ).publish()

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
        Ref("ip.macro/1.0"),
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

    macro.interfaces = {
        "vectra.rtl": InterfaceData(
            version="1.0", metadata={"rtl_kind": "hard-macro", "rtl": {"top": "macro"}}
        )
    }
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
    with patch.object(reader._client, "materialize", wraps=reader._client.materialize) as fetch:
        abstract = source_list(reader, project, "soc", resolver=_FILTER, target="synth")
    assert tuple(path.name for path in abstract.files) == (
        "shared.sv",
        "only_macro.sv",
        "top.sv",
        "unrelated.sv",
    )
    assert abstract.files_for(*abstract.dependencies) == (abstract.files[0],)
    assert abstract.tops == ("soc",)
    assert not abstract.defines and abstract.omitted_dependencies == (macro,)
    assert all(
        package.ref.repr_notime() != str(macro)
        for call in fetch.call_args_list
        for package in call.args[2]
    )

    other = source_list(reader, project, "unrelated", resolver=_FILTER, target="synth")
    assert other.files == abstract.files
    assert other.omitted_dependencies == abstract.omitted_dependencies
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
    assert full.files_for(*abstract.dependencies) == abstract.files_for(*abstract.dependencies)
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
    physical = source_list(reader, project, "soc", resolver=_FILTER)
    assert physical.blackboxes == ("macro",)
    assert "macro.sv" not in {file.name for file in physical.files}
    assert not physical.defines
    with pytest.raises(InvalidPackage, match=r"Conflicting RTL targets for ip\.shared"):
        source_list(reader, project, "soc")

    manifest.write_text(manifest.read_text() + "      ip.shared: default\n")
    full = source_list(reader, project, "soc")
    assert full.defines == ("MACRO_DETAIL",)
    assert "selects RTL target 'default' for ip.shared" in caplog.text
    assert "requested 'synth'" in caplog.text


@pytest.mark.conan_remote
def test_single_unit_only_tracks_excluded_macro_top(
    macro_project: tuple[Sandbox, PackageRecipe, Ref],
) -> None:
    env, project, _ = macro_project
    reader = env.new_catalog()
    source = source_list(reader, project, "soc", resolver=_FILTER)
    assert source.blackboxes == ("macro",)
    full = source_list(reader, project, "soc")
    assert full.blackboxes == ()


def test_rtl_recipe_rejects_invalid_fixed_top(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = write_rtl_recipe(tmp_path, Ref("ip.dev/1.0"), "    fixed_top = 1\n")
    with pytest.raises(CatalogError, match="fixed_top must be a boolean"):
        catalog.read_recipe(recipe)


@pytest.mark.parametrize(
    ("version", "message"),
    [(None, "Missing interface vectra.rtl"), ("2.0", "Incompatible interface")],
)
def test_rtl_package_requires_compatible_schema(version: str | None, message: str) -> None:
    record = Record(
        Ref("cpu/1.0"),
        has_source=True,
        interfaces={"vectra.rtl": InterfaceData(version=version, metadata={"rtl_kind": "soft-ip"})}
        if version
        else {},
    )
    with pytest.raises(InvalidPackage, match=message):
        RtlSources(record)


@pytest.mark.parametrize(
    ("metadata", "message"),
    [
        ({"rtl": {"top": 4}}, "RTL top"),
        ({"rtl": {"unexpected": True}}, "Invalid RTL package configuration"),
    ],
)
def test_rtl_checks_metadata_before_reading_files(
    metadata: dict[str, JsonValue], message: str
) -> None:
    record = Record(
        Ref("cells/1.0"), interfaces={"vectra.rtl": InterfaceData(version="1.0", metadata=metadata)}
    )
    for check in (RtlSources.check_interface, RtlSources):
        with pytest.raises(InvalidPackage, match=rf"cells/1.0.*{message}"):
            check(record)


@pytest.mark.conan_remote
@pytest.mark.parametrize("boundary", [True, False])
def test_custom_rtl_boundary(catalog: Catalog, tmp_path: Path, *, boundary: bool) -> None:
    path = write_rtl_recipe(
        tmp_path / "block",
        Ref("block/1.0"),
        f"    fixed_top = {boundary}\n"
        "    track_sources = False\n    artifacts = {'rtl/model.sv': 'model.sv'}\n",
    )
    (path.parent / "rtl").mkdir()
    (path.parent / "model.sv").write_text("module model; endmodule")
    (path.parent / "rtl/sources.yaml").write_text(
        "filesets: {rtl: {add: [model.sv]}}\ntargets: {synth: {filesets: [rtl], tops: [model]}}\n"
    )
    release = catalog.prepare(locked_recipe(catalog, path)).publish()
    assert (RtlSources(release).metadata is not None) == boundary
    path = write_rtl_recipe(tmp_path / "root", Ref("root/1.0"), '    requires = ("block/1.0",)\n')
    (path.parent / "sources.yaml").write_text("{}")
    result = source_list(catalog, locked_recipe(catalog, path), target="synth", resolver=_FILTER)
    assert (release.ref in result.omitted_dependencies) == boundary
    assert [f.name for f in result.files] == ([] if boundary else ["model.sv"])


@pytest.mark.conan_remote
def test_select_and_stop_are_independent(
    macro_project: tuple[Sandbox, PackageRecipe, Ref], tmp_path: Path
) -> None:
    env, _, block = macro_project
    root = tmp_path / "single-path"
    path = write_rtl_recipe(root, Ref("design/1.0"), f"    requires = ({str(block)!r},)\n")
    (root / "sources.yaml").write_text("targets: {synth: {}}")
    project = locked_recipe(env.catalog, path)
    for include, stop, expected in (
        (True, False, ["shared.sv", "macro.sv", "private.sv"]),
        (False, False, ["shared.sv"]),
        (True, True, ["macro.sv", "private.sv"]),
        (False, True, []),
    ):
        policy = RtlResolver(
            select=None if include else lambda item: item.ref != block,
            stop_at=_fixed if stop else None,
        )
        sources = source_list(env.catalog, project, target="synth", resolver=policy)
        assert [path.name for path in sources.files] == expected
        assert (block in sources.omitted_dependencies) != include
