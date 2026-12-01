"""Generate RTL source lists from declarations and existing Conan dependencies."""

from pathlib import Path

import pytest

from coreref.api.catalog import Catalog
from coreref.api.errors import InvalidPackage
from coreref.api.graph import Graph
from coreref.api.records import LocalRecord, Ref
from coreref.api.rtl import source_list
from coreref.testing import git_repository, git_upstream
from coreref.testing.configuration import configured_home
from coreref.tools.manifest import ManifestFile


def test_source_order_targets_and_paths_relative_to_each_manifest(tmp_path: Path) -> None:
    (tmp_path / "modules.yml").write_text(
        """modules:
  top:
    deps: {local: [helper]}
    rtl_src:
      - top.sv
      - regex: 'sim_[a-z]+\\.sv'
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
    rtl_src: ['helper_[ab].sv']
    pkg_src: [helper_pkg.sv]
    modesl_src: [helper_model.sv]
    incdirs: [../include]
"""
    )
    inc = tmp_path / "include"
    inc.mkdir()
    for path in (
        "top.sv",
        "top_tb.sv",
        "sim_second.sv",
        "sim_first.sv",
        "rtl/helper_b.sv",
        "rtl/helper_a.sv",
        "rtl/helper_pkg.sv",
        "rtl/helper_model.sv",
    ):
        (tmp_path / path).touch()
    graph = Graph(
        Catalog(configured_home(tmp_path / "conan")),
        LocalRecord(Ref("ip.dev/1.0"), source=tmp_path),
    )
    listing = source_list(graph, "top_tb", targets=["SIM"])
    assert tuple(path.name for path in listing.rtl_src) == (
        "helper_a.sv",
        "helper_b.sv",
        "top.sv",
        "sim_first.sv",
        "sim_second.sv",
        "top_tb.sv",
    )
    assert listing.files[0] == rtl / "helper_pkg.sv"
    assert listing.model_src == (rtl / "helper_model.sv",)
    assert listing.incdirs == (inc,)
    assert listing.defines == ("ALWAYS", "IS_SIM")
    assert source_list(graph, "top").defines == ("ALWAYS",)


@pytest.mark.parametrize(
    ("declarations", "error"),
    [
        ("top: {deps: {local: [top]}}", "RTL module dependency cycle"),
        ("top: {deps: {local: [missing]}}", "Unknown RTL module 'missing'"),
        ("top: {rtl_src: [{path: bad.sv, when: 'SIM or fn()'}]}", "Invalid target condition"),
        ("top: {rtl_src: [../escape.sv]}", "escapes the source tree"),
        ("top: {rtl_src: [unavailable.sv]}", "Missing source path"),
        ("top: {deps: {external: [{name: ip.missing, imports: [ip]}]}}", "direct RTL dependency"),
    ],
)
def test_invalid_rtl_declarations(tmp_path: Path, declarations: str, error: str) -> None:
    (tmp_path / "module.yaml").write_text(f"modules:\n  {declarations}\n")
    graph = Graph(
        Catalog(configured_home(tmp_path / "conan")),
        LocalRecord(Ref("ip.dev/1.0"), source=tmp_path),
    )
    with pytest.raises(InvalidPackage, match=error):
        source_list(graph, "top", targets=["SIM"])


def test_duplicate_module_names_across_files(tmp_path: Path) -> None:
    for name in ("module.yaml", "modules.yml"):
        (tmp_path / name).write_text("modules: {top: {}}\n")
    graph = Graph(
        Catalog(configured_home(tmp_path / "conan")),
        LocalRecord(Ref("ip.dev/1.0"), source=tmp_path),
    )
    with pytest.raises(InvalidPackage, match="Duplicate RTL module 'top'"):
        source_list(graph, "top")


def test_rtl_manifest_requires_a_macro_top(tmp_path: Path) -> None:
    manifest_file = tmp_path / "dependencies.yaml"
    manifest_file.write_text("ref: ip.dev/1.0\nrtl: {kind: hard-macro}\n")
    with pytest.raises(InvalidPackage, match="requires a fixed RTL top"):
        ManifestFile(manifest_file)


def test_manifest_round_trips_rtl_and_custom_payload(tmp_path: Path) -> None:
    path = tmp_path / "dependencies.yaml"
    path.write_text("ref: ip.dev/1.0\nrtl: {kind: hard-macro, top: top}\npayload: {owner: impl}\n")
    manifest = ManifestFile(path)
    manifest.save()
    assert ManifestFile(path).record.payload == {
        "owner": "impl",
        "rtl": {"kind": "hard-macro", "top": "top", "targets": []},
    }


@pytest.mark.conan_remote
def test_published_rtl_source_lists_use_manifest_dependencies(
    catalog: Catalog, tmp_path: Path
) -> None:
    macro = git_repository(
        tmp_path / "macro",
        {
            "dependencies.yaml": (
                "ref: ip.macro/1.0\nrtl: {kind: hard-macro, top: macro, targets: [SYN]}\n"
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
    manifest = ManifestFile(macro / "dependencies.yaml")
    published = catalog.publish(manifest.resolve(catalog))
    assert published.has_source
    assert published.payload == {"rtl": {"kind": "hard-macro", "top": "macro", "targets": ("SYN",)}}
    assert source_list(Graph(catalog, published.ref)).files[0].name == "macro_impl.sv"

    library = git_repository(
        tmp_path / "library",
        {
            "dependencies.yaml": "ref: ip.lib.rtl.default/1.0\nrtl: {kind: soft-ip}\n",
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
    catalog.publish(ManifestFile(library / "dependencies.yaml").resolve(catalog))
    consumer = tmp_path / "consumer"
    consumer.mkdir()
    (consumer / "dependencies.yaml").write_text(
        "ref: ip.soc/1.0\nrtl: {kind: soft-ip}\n"
        "dependencies: [ip.macro/1.0, ip.lib.rtl.default/1.0]\n"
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
    graph = ManifestFile(consumer / "dependencies.yaml").resolve(catalog)
    assert tuple(path.name for path in source_list(graph, "soc").files) == (
        "macro_impl.sv",
        "internal.sv",
        "helper_sim.sv",
        "soc.sv",
    )
    for name in ("bad-macro-target", "bad-macro-top"):
        with pytest.raises(InvalidPackage, match="fixes RTL top"):
            source_list(graph, name)
    with pytest.raises(InvalidPackage, match="not exported"):
        source_list(graph, "bad-private-import")
