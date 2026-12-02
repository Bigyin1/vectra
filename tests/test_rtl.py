"""Generate RTL source lists from declarations and existing Conan dependencies."""

from pathlib import Path
from unittest.mock import patch

import pytest

from tests.helpers import locked_recipe, rtl_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, Conflict, InvalidPackage, NotFound
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Record, Ref
from vectra.api.rtl import RtlKind, RtlMetadata, RtlPackage, macro_artifacts, source_list
from vectra.testing import LocalServer, Sandbox, git_repository, git_upstream
from vectra.testing.configuration import configured_home


@pytest.mark.parametrize(
    ("ref", "has_source"),
    [("ip.cpu/1.0", False), ("ip.cpu.dft.output/1.0", True)],
)
def test_rtl_package_rejects_non_rtl_records(ref: str, has_source: bool) -> None:
    with pytest.raises(InvalidPackage, match="is not an RTL source package"):
        RtlPackage(Record(Ref(ref), has_source=has_source))


def test_source_order_targets_and_paths_relative_to_each_manifest(tmp_path: Path) -> None:
    (tmp_path / "modules.yml").write_text(
        """modules:
  top:
    deps: {local: [helper, independent]}
    rtl_src:
      - top.sv
      - path: 'sim_*.sv'
        when: SIM and not FPGA
    defines: [ALWAYS, {def: IS_SIM, when: SIM}]
  top_tb:
    testbench: true
    deps: {local: [top]}
    rtl_src: [top_tb.sv]
"""
    )
    rtl = tmp_path / "rtl"
    rtl.mkdir()
    (rtl / "module.yaml").write_text(
        """modules:
  helper:
    deps: {local: [base]}
    rtl_src: ['helper_[ab].sv']
    pkg_src: [helper_pkg.sv]
    modesl_src: [helper_model.sv]
    incdirs: [../include]
  base: {rtl_src: [base.sv]}
  independent: {rtl_src: [independent.sv]}
"""
    )
    inc = tmp_path / "include"
    inc.mkdir()
    for path in (
        "top.sv",
        "top_tb.sv",
        "sim_second.sv",
        "sim_first.sv",
        "rtl/base.sv",
        "rtl/independent.sv",
        "rtl/helper_b.sv",
        "rtl/helper_a.sv",
        "rtl/helper_pkg.sv",
        "rtl/helper_model.sv",
    ):
        (tmp_path / path).touch()
    catalog = Catalog(configured_home(tmp_path / "conan"))
    project = locked_recipe(catalog, write_rtl_recipe(tmp_path, Ref("ip.dev/1.0")))
    listing = source_list(catalog, project, "top_tb", targets=["SIM"])
    assert tuple(path.name for path in listing.rtl_src) == (
        "base.sv",
        "helper_a.sv",
        "helper_b.sv",
        "independent.sv",
        "top.sv",
        "sim_first.sv",
        "sim_second.sv",
        "top_tb.sv",
    )
    assert listing.files[0] == rtl / "helper_pkg.sv"
    assert listing.model_src == (rtl / "helper_model.sv",)
    assert listing.incdirs == (inc,)
    assert listing.defines == ("ALWAYS", "IS_SIM")
    assert source_list(catalog, project, "top").defines == ("ALWAYS",)


@pytest.mark.parametrize(
    ("declarations", "error"),
    [
        ("top: {deps: {local: [top]}}", "RTL module dependency cycle"),
        (
            "top: {deps: {local: [helper]}}\n  helper: {deps: {local: [top]}}",
            r"RTL module dependency cycle: top .* -> helper .* -> top",
        ),
        ("top: {deps: {local: [missing]}}", "Unknown RTL module 'missing'"),
        ("top: {rtl_src: [{path: bad.sv, when: 'SIM or fn()'}]}", "Invalid target condition"),
        ("top: {rtl_src: [../escape.sv]}", "escapes the source tree"),
        ("top: {rtl_src: [unavailable.sv]}", "Missing source path"),
        ("top: {deps: {external: [{name: ip.missing, imports: [ip]}]}}", "direct RTL dependency"),
    ],
)
def test_invalid_rtl_declarations(tmp_path: Path, declarations: str, error: str) -> None:
    (tmp_path / "module.yaml").write_text(f"modules:\n  {declarations}\n")
    catalog = Catalog(configured_home(tmp_path / "conan"))
    project = locked_recipe(catalog, write_rtl_recipe(tmp_path, Ref("ip.dev/1.0")))
    with pytest.raises(InvalidPackage, match=error):
        source_list(catalog, project, "top", targets=["SIM"])


def test_duplicate_module_names_across_files(tmp_path: Path) -> None:
    for name in ("module.yaml", "modules.yml"):
        (tmp_path / name).write_text("modules: {top: {}}\n")
    catalog = Catalog(configured_home(tmp_path / "conan"))
    project = locked_recipe(catalog, write_rtl_recipe(tmp_path, Ref("ip.dev/1.0")))
    with pytest.raises(InvalidPackage, match="Duplicate RTL module 'top'"):
        source_list(catalog, project, "top")


def test_rtl_recipe_requires_a_macro_top(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(
        tmp_path, Ref("ip.dev/1.0"), "    rtl = RtlMetadata(RtlKind.HARD_MACRO)\n"
    )
    with pytest.raises(CatalogError, match="requires a fixed RTL top"):
        catalog.read_recipe(path)


@pytest.mark.conan_remote
def test_published_rtl_source_lists_use_recipe_dependencies(
    catalog: Catalog, tmp_path: Path
) -> None:
    macro = git_repository(
        tmp_path / "macro",
        {
            "conanfile.py": rtl_recipe(
                Ref("ip.macro/1.0"),
                '    rtl = RtlMetadata(RtlKind.HARD_MACRO, top="macro", targets=("SYN",))\n',
            ),
            "module.yaml": """modules:
  macro:
    exported: true
    rtl_src: [{path: macro_impl.sv, when: SYN}]
  alternative: {exported: true}
""",
            "macro_impl.sv": "module macro; endmodule\n",
        },
    )
    git_upstream(macro, tmp_path / "macro.git")
    published = locked_recipe(catalog, macro / "conanfile.py", commit=True).publish(catalog)
    assert published.has_source
    assert published.payload == {
        "stage": "rtl",
        "rtl": {"kind": "hard-macro", "top": "macro", "targets": ("SYN",)},
    }
    rtl = RtlPackage(catalog.info(published.ref))
    assert rtl.ref == published.ref
    assert rtl.source is None
    assert rtl.metadata == RtlMetadata(RtlKind.HARD_MACRO, "macro", ("SYN",))
    assert rtl.sources(catalog).files[0].name == "macro_impl.sv"
    with pytest.raises(InvalidPackage, match="Hard macro fixes RTL top"):
        rtl.sources(catalog, targets=["SIM"])
    assert RtlPackage(catalog.get_with_sources(published.ref)).source is not None

    library = git_repository(
        tmp_path / "library",
        {
            "conanfile.py": rtl_recipe(Ref("ip.lib.rtl.default/1.0")),
            "module.yaml": """modules:
  helper:
    exported: true
    rtl_src: [{path: helper_sim.sv, when: SIM}, {path: helper_default.sv, when: not SIM}]
    deps: {local: [internal]}
  internal:
    rtl_src: [internal.sv]
""",
            "internal.sv": "module internal; endmodule\n",
            "helper_sim.sv": "module helper; endmodule\n",
            "helper_default.sv": "module helper; endmodule\n",
        },
    )
    git_upstream(library, tmp_path / "library.git")
    locked_recipe(catalog, library / "conanfile.py", commit=True).publish(catalog)
    consumer = tmp_path / "consumer"
    consumer.mkdir()
    path = write_rtl_recipe(
        consumer,
        Ref("ip.soc/1.0"),
        '    requires_packages = ("ip.macro/1.0", "ip.lib.rtl.default/1.0")\n',
    )
    (consumer / "module.yaml").write_text("""modules:
  soc:
    rtl_src: [soc.sv]
    deps:
      external:
        - {name: ip.macro, imports: [macro]}
        - {name: lib, imports: [helper], targets: [SIM]}
  bad-macro-target:
    deps: {external: [{name: ip.macro, imports: [macro], targets: []}]}
  bad-macro-top:
    deps: {external: [{name: ip.macro, imports: [alternative]}]}
  bad-private-import:
    deps: {external: [{name: ip.lib, imports: [internal]}]}
""")
    (consumer / "soc.sv").touch()
    project = locked_recipe(catalog, path)
    assert tuple(path.name for path in source_list(catalog, project, "soc").files) == (
        "macro_impl.sv",
        "internal.sv",
        "helper_sim.sv",
        "soc.sv",
    )
    for name in ("bad-macro-target", "bad-macro-top"):
        for exclude_macros in (False, True):
            with pytest.raises(InvalidPackage, match="fixes RTL top"):
                source_list(catalog, project, name, exclude_macros=exclude_macros)
    with pytest.raises(InvalidPackage, match="not exported"):
        source_list(catalog, project, "bad-private-import")


@pytest.fixture
def macro_project(conan_server: LocalServer, tmp_path: Path) -> tuple[Sandbox, PackageRecipe, Ref]:
    env = Sandbox(conan_server, tmp_path / "sandbox")
    shared = env.publish(
        env.package(
            Ref("ip.shared/1.0"),
            sources={
                "module.yaml": "modules: {shared: {exported: true, rtl_src: [shared.sv]}}\n",
                "shared.sv": "module shared; endmodule\n",
            },
        )
    )
    macro = env.package(
        Ref("ip.macro.rtl.default/1.0"),
        sources={
            "module.yaml": """modules:
  macro:
    exported: true
    rtl_src: [macro.sv]
    defines: [MACRO_DETAIL]
    deps:
      local: [private]
      external: [{name: ip.shared, imports: [shared]}]
  private:
    rtl_src: [private.sv]
""",
            "macro.sv": "module macro; endmodule\n",
            "private.sv": "module private; endmodule\n",
        },
    )
    macro.payload = {"rtl": {"kind": "hard-macro", "top": "macro", "targets": []}}
    release = env.publish(macro, dependencies=(shared.ref,))
    consumer = tmp_path / "soc"
    dependencies = (str(release.ref), str(shared.ref))
    path = write_rtl_recipe(
        consumer, Ref("ip.soc/1.0"), f"    requires_packages = {dependencies!r}\n"
    )
    (consumer / "top.sv").touch()
    (consumer / "module.yaml").write_text("""modules:
  soc:
    rtl_src: [top.sv]
    deps:
      external:
        - {name: ip.macro, imports: [macro]}
        - {name: ip.shared, imports: [shared]}
  only-macro:
    deps: {external: [{name: ip.macro, imports: [macro]}]}
  unrelated: {rtl_src: [top.sv]}
""")
    return env, locked_recipe(env.catalog, path), release.ref


@pytest.mark.conan_remote
def test_source_list_cuts_macro_branches_and_keeps_shared_modules(
    macro_project: tuple[Sandbox, PackageRecipe, Ref],
) -> None:
    env, project, macro = macro_project
    reader = env.new_catalog()
    with patch.object(reader._client, "install", wraps=reader._client.install) as fetch:
        abstract = source_list(reader, project, "soc", exclude_macros=True)
    assert tuple(path.name for path in abstract.files) == ("shared.sv", "top.sv")
    assert not abstract.defines and abstract.macros == (macro,)
    assert not any(call.args[1].get(str(macro)) for call in fetch.call_args_list)
    assert not source_list(reader, project, "only-macro", exclude_macros=True).files
    assert not source_list(reader, project, "unrelated", exclude_macros=True).macros
    full = source_list(reader, project, "soc")
    assert tuple(path.name for path in full.files) == (
        "private.sv",
        "shared.sv",
        "macro.sv",
        "top.sv",
    )
    assert full.defines == ("MACRO_DETAIL",)


@pytest.mark.conan_remote
def test_macro_artifacts_follow_exact_rtl_lineage_and_download_only_selected_binary(
    macro_project: tuple[Sandbox, PackageRecipe, Ref],
) -> None:
    env, project, macro = macro_project
    synth = env.publish(
        env.package(Ref("ip.macro.be.netlist/1.0"), files={"heavy.v": "netlist"}),
        dependencies=(macro,),
    )
    abstract = env.publish(
        env.package(Ref("ip.macro.be.lib-lef/1.0"), files={"macro.lib": "lib", "macro.lef": "lef"}),
        dependencies=(synth.ref,),
    )
    env.publish(env.package(Ref("ip.macro.be.lib-lef/2.0"), files={"wrong.lef": "another version"}))
    other_rtl = env.publish(env.package(macro.without_revision()))
    env.publish(env.package(abstract.ref.without_revision()), dependencies=(other_rtl.ref,))
    reader = env.new_catalog()
    sources = source_list(reader, project, "only-macro", exclude_macros=True)
    with patch.object(reader._client, "run", wraps=reader._client.run) as commands:
        (artifact,) = macro_artifacts(reader, sources, "lib-lef")
    downloads = [
        call.args[1]
        for call in commands.call_args_list
        if call.args[0] == "download" and "--only-recipe" not in call.args
    ]
    assert len(downloads) == 1 and downloads[0].startswith(f"{abstract.ref}:")
    assert artifact.ref == abstract.ref
    assert artifact.files["macro.lib"].read_text() == "lib"
    assert artifact.files["macro.lef"].read_text() == "lef"
    for artifact_type in ("gds", "default"):
        with pytest.raises(NotFound, match=f"No '{artifact_type}' artifact"):
            macro_artifacts(reader, sources, artifact_type)
    env.publish(env.package(Ref("ip.macro.signoff.lib-lef/1.0")), dependencies=(macro,))
    with pytest.raises(Conflict, match="Multiple 'lib-lef' artifacts"):
        macro_artifacts(env.new_catalog(), sources, "lib-lef")
