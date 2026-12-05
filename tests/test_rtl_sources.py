"""Find and order HDL sources with Astli using the resolved Conan components."""

import json
from pathlib import Path

import pytest

from tests.helpers import locked_recipe, write_rtl_recipe
from vectra._internal.rtl_manifest import Sources
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.api.rtl import source_list
from vectra.testing import LocalServer, Sandbox
from vectra.testing.configuration import configured_home
from vectra.testing.git import write_files


def test_astli_discovers_packages_and_includes_without_a_manifest(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    root = tmp_path / "project"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"))
    files = write_files(
        root,
        {
            "include/flags.svh": "`define PICK\n",
            "rtl/widths $model.sv": "package widths_pkg; parameter WIDTH = 4; endpackage\n",
            "rtl/chosen.sv": "module chosen; endmodule\n",
            "rtl/unused.sv": "module unused; endmodule\n",
            "rtl/top.sv": """\
`include "flags.svh"
module top;
  import widths_pkg::*;
  logic [WIDTH-1:0] x;
`ifdef PICK
  chosen u();
`endif
endmodule
""",
        },
    )
    sources = source_list(catalog, locked_recipe(catalog, path), "top")
    assert sources.files[-1] == files["rtl/top.sv"]
    assert set(sources.files[:-1]) == {files["rtl/widths $model.sv"], files["rtl/chosen.sv"]}
    assert sources.incdirs == (root / "include",)


def test_variants_disambiguate_candidate_definitions(tmp_path: Path) -> None:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    path = write_rtl_recipe(tmp_path, Ref("ip.top/1.0"))
    files = write_files(
        tmp_path,
        {
            "top.sv": "module top; implementation impl(); endmodule\n",
            "fast/impl.sv": "`ifdef FAST\nmodule implementation; endmodule\n`endif\n",
            "safe/impl.sv": "module implementation; endmodule\n",
            "sources.yaml": """\
sources: [top.sv]
default_variant: fast
variants:
  fast:
    sources: [fast/*.sv]
    defines: [FAST]
  safe:
    sources: [safe]
""",
        },
    )
    recipe = locked_recipe(catalog, path)
    fast = source_list(catalog, recipe, "top")
    assert fast.files == (files["fast/impl.sv"], files["top.sv"])
    assert fast.defines == ("FAST",)
    safe = source_list(catalog, recipe, "top", variant="safe")
    assert safe.files == (files["safe/impl.sv"], files["top.sv"])
    assert safe.defines == ()
    with pytest.raises(InvalidPackage, match="Unknown RTL variant 'missing'"):
        source_list(catalog, recipe, "top", variant="missing")

    files["sources.yaml"].write_text("sources: [., fast]\ndefines: [FAST]\n")
    with pytest.raises(InvalidPackage, match="implementation"):
        source_list(catalog, recipe, "top")


@pytest.mark.conan_remote
def test_transitive_variant_requests_must_agree(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path / "sandbox")
    storage = env.publish(
        env.package(
            Ref("ip.storage/1.0"),
            sources={
                "sources.yaml": "variants: {fast: {sources: [fast]}, safe: {sources: [safe]}}\n",
                "fast/fast.sv": "module storage; endmodule\n",
                "safe/safe.sv": "module storage; endmodule\n",
            },
        )
    )
    cache = env.publish(
        env.package(
            Ref("ip.cache/1.0"),
            sources={
                "sources.yaml": """\
sources: [cache.sv]
variants:
  optimized:
    dependency_variants: {ip.storage: fast}
""",
                "cache.sv": "module cache; storage s(); endmodule\n",
            },
        ),
        dependencies=(storage.ref,),
    )
    root = tmp_path / "root"
    path = write_rtl_recipe(root, Ref("ip.top/1.0"), '    requires_packages = ("ip.cache/1.0",)\n')
    write_files(
        root,
        {
            "top.sv": "module top; cache c(); endmodule\n",
            "sources.yaml": "sources: [top.sv]\ndependency_variants: {ip.cache: optimized}\n",
        },
    )
    recipe = locked_recipe(env.catalog, path)
    sources = source_list(env.catalog, recipe, "top")
    assert tuple(file.name for file in sources.files) == ("fast.sv", "cache.sv", "top.sv")

    display = env.publish(
        env.package(
            Ref("ip.display/1.0"),
            sources={
                "sources.yaml": "sources: [.]\ndependency_variants: {ip.storage: safe}\n",
                "display.sv": "module display; storage s(); endmodule\n",
            },
        ),
        dependencies=(storage.ref,),
    )
    deps = (str(cache.ref), str(display.ref))
    path = write_rtl_recipe(root, recipe.record.ref, f"    requires_packages = {deps!r}\n")
    with pytest.raises(InvalidPackage, match=r"Conflicting RTL variants for ip\.storage") as error:
        source_list(env.catalog, locked_recipe(env.catalog, path), "top")
    assert "'fast' from ip.cache" in str(error.value)
    assert "'safe' from ip.display" in str(error.value)


def test_sources_schema_matches_manifest() -> None:
    schema = Path(__file__).resolve().parents[1] / "schemas/sources.schema.json"
    assert json.loads(schema.read_text()) == Sources.model_json_schema()
