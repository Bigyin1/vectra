"""Generate RTL source lists from declarations and existing Conan dependencies."""

from pathlib import Path
from unittest.mock import patch

import pytest

from tests.helpers import locked_recipe, rtl_recipe, write_rtl_recipe
from vectra._internal.publication import PackageInput
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, Conflict, InvalidPackage, NotFound
from vectra.api.recipes import PackageRecipe
from vectra.api.records import ComponentKind, Record, Ref
from vectra.api.rtl import RtlMetadata, RtlPackage, macro_artifacts, source_list
from vectra.testing import LocalServer, Sandbox, git_repository, git_upstream
from vectra.testing.configuration import configured_home


@pytest.mark.parametrize(
    ("ref", "has_source"),
    [("ip.cpu/1.0", False), ("ip.cpu.dft.output/1.0", True)],
)
def test_rtl_package_rejects_non_rtl_records(ref: str, has_source: bool) -> None:
    with pytest.raises(InvalidPackage, match="is not an RTL source package"):
        RtlPackage(Record(Ref(ref), has_source=has_source))


def test_rtl_recipe_requires_a_macro_top(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(
        tmp_path, Ref("ip.dev/1.0"), "    component_kind = ComponentKind.HARD_MACRO\n"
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
                Ref("ip.macro/1.0"), "    component_kind = ComponentKind.HARD_MACRO\n"
            ),
            "sources.yaml": (
                "sources: [rtl]\ndefault_target: synth\ntargets: {synth: {tops: [macro]}}\n"
            ),
            "rtl/macro_impl.sv": "module macro; endmodule\n",
        },
    )
    git_upstream(macro, tmp_path / "macro.git")
    published = locked_recipe(catalog, macro / "conanfile.py", commit=True).publish(catalog)
    rtl = RtlPackage(catalog.info(published.ref))
    assert rtl.ref == published.ref and rtl.source is None
    assert rtl.component_kind is ComponentKind.HARD_MACRO
    assert rtl.metadata == RtlMetadata(top="macro", target="synth")
    assert published.payload == {"stage": "rtl", "rtl": {"top": "macro", "target": "synth"}}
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
    assert selected.defines == ("SIM",)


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
            "sources.yaml": "sources: [.]\ndefines: [MACRO_DETAIL]\n",
            "macro.sv": "module macro; private priv(); shared common(); endmodule\n",
            "private.sv": "module private; endmodule\n",
        },
    )
    macro.component_kind = ComponentKind.HARD_MACRO
    macro.payload = {"rtl": {"top": "macro"}}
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
    other_rtl = env.publish(
        PackageInput(macro.without_revision(), component_kind=ComponentKind.HARD_MACRO)
    )
    _publish_macro_result(
        env, abstract.ref.without_revision(), other_rtl.ref, (other_rtl.ref,), files={}
    )
    reader = env.new_catalog()
    sources = source_list(reader, project, "only_macro", exclude_macros=True)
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
    with pytest.raises(NotFound, match="No 'gds' result"):
        macro_artifacts(reader, sources, "gds")
    with pytest.raises(Conflict, match="already published"):
        _publish_macro_result(env, Ref("ip.macro.signoff.lib-lef/1.0"), macro, (macro,), files={})
    assert env.new_catalog().get_result(macro, "lib-lef").ref == abstract.ref


def _publish_macro_result(
    env: Sandbox, ref: Ref, primary: Ref, dependencies: tuple[Ref, ...], *, files: dict[str, str]
) -> Record:
    result = env.package(ref, files=files)
    result.primary_ref = primary
    result.component_kind = ComponentKind.HARD_MACRO
    return env.publish(result, dependencies=dependencies)
