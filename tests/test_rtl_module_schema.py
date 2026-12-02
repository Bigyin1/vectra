"""Validate the module manifest schema and external RTL import contracts."""

import json
from pathlib import Path

import pytest

from tests.helpers import locked_recipe, write_rtl_recipe
from vectra._internal.rtl import _ModuleFile
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Ref
from vectra.api.rtl import source_list
from vectra.api.workspace import Workspace
from vectra.testing.configuration import configured_home
from vectra.testing.git import write_files

_ROOT = Path(__file__).resolve().parents[1]
_EDITOR_SCHEMA = _ROOT / "schemas/modules.schema.json"


def test_editor_schema_matches_module_validation_model() -> None:
    schema = json.loads(_EDITOR_SCHEMA.read_text(encoding="utf-8"))

    assert schema == _ModuleFile.model_json_schema()


@pytest.mark.parametrize(
    "name",
    [
        "cpu/rtl/module.yaml",
        "irq-router/rtl/modules.yml",
        "soc/rtl/module.yaml",
        "sram-256x32/rtl/modules.yml",
        "sram-512x64/rtl/modules.yml",
        "stdlib/rtl/modules.yml",
        "techlib/rtl/modules.yml",
    ],
)
def test_example_module_file_references_editor_schema(name: str) -> None:
    path = _ROOT / "examples/stub-flow/projects" / name
    modeline = path.read_text(encoding="utf-8").splitlines()[0]
    prefix = "# $schema: "

    assert modeline.startswith(prefix)
    assert (path.parent / modeline.removeprefix(prefix)).resolve() == _EDITOR_SCHEMA


@pytest.mark.parametrize(
    ("document", "diagnostic"),
    [
        pytest.param("", "Input should be a valid dictionary", id="empty-document"),
        pytest.param("[modules, top]", "Input should be a valid dictionary", id="root-list"),
        pytest.param("modules: [top]", r"\nmodules\n", id="modules-list"),
        pytest.param("modules: {top: [top.sv]}", r"modules\.top\n", id="module-list"),
        pytest.param("modules: {'': {}}", r"modules\..*\[key\]", id="empty-module-name"),
        pytest.param(
            "modules: {top: {exported: 'true'}}", r"modules\.top\.exported", id="quoted-bool"
        ),
        pytest.param(
            "modules: {top: {testbench: 1}}", r"modules\.top\.testbench", id="integer-bool"
        ),
        pytest.param(
            "modules: {top: {rtl_src: top.sv}}", r"modules\.top\.rtl_src", id="path-scalar"
        ),
        pytest.param(
            "modules: {top: {pkg_src: [true]}}", r"modules\.top\.pkg_src\.0", id="path-bool"
        ),
        pytest.param(
            "modules: {top: {unknown_field: []}}",
            r"modules\.top\.unknown_field",
            id="unknown-module-field",
        ),
        pytest.param(
            "modules: {top: {deps: {locals: [base]}}}",
            r"modules\.top\.deps\.locals",
            id="misspelled-dependency-field",
        ),
        pytest.param(
            "modules: {top: {deps: {external: {name: ip.lib, imports: [lib]}}}}",
            r"modules\.top\.deps\.external",
            id="external-mapping",
        ),
        pytest.param(
            "modules: {top: {deps: {external: [{imports: [lib]}]}}}",
            r"modules\.top\.deps\.external\.0\.name",
            id="external-without-name",
        ),
        pytest.param(
            "modules: {top: {deps: {external: [{name: ip.lib, imports: []}]}}}",
            r"modules\.top\.deps\.external\.0\.imports",
            id="no-imported-modules",
        ),
        pytest.param(
            "modules: {top: {deps: {external: [{name: ip.lib, imports: lib}]}}}",
            r"modules\.top\.deps\.external\.0\.imports",
            id="import-scalar",
        ),
        pytest.param(
            "modules: {top: {deps: {external: [{name: ip.lib, imports: ['']}]}}}",
            r"modules\.top\.deps\.external\.0\.imports\.0",
            id="empty-import-name",
        ),
        pytest.param(
            "modules: {top: {deps: {external: [{name: ip.lib, imports: [lib], targets: [1]}]}}}",
            r"modules\.top\.deps\.external\.0\.targets\.0",
            id="integer-target",
        ),
        pytest.param("modules: {top: [}", "expected the node content", id="malformed-yaml"),
    ],
)
def test_invalid_module_schema_reports_the_manifest_and_field(
    tmp_path: Path, document: str, diagnostic: str
) -> None:
    manifest = tmp_path / "modules.yaml"
    manifest.write_text(document)
    catalog = Catalog(configured_home(tmp_path / "conan"))
    project = locked_recipe(catalog, write_rtl_recipe(tmp_path, Ref("ip.dev/1.0")))

    with pytest.raises(InvalidPackage, match=diagnostic) as raised:
        source_list(catalog, project, "top")

    assert str(raised.value).startswith(f"Invalid RTL module file {manifest.resolve()}:")


@pytest.fixture
def local_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Catalog, Workspace]:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    monkeypatch.chdir(tmp_path)
    return catalog, Workspace(catalog, tmp_path / "conanws.yml")


@pytest.fixture
def target_library_project(
    local_workspace: tuple[Catalog, Workspace], tmp_path: Path
) -> tuple[Catalog, PackageRecipe, Path]:
    catalog, workspace = local_workspace
    library = tmp_path / "library"
    write_rtl_recipe(
        library,
        Ref("ip.library/1.0"),
        '    rtl = RtlMetadata(RtlKind.SOFT_IP, targets=("SIM", "TRACE"))\n',
    )
    write_files(
        library,
        {
            "modules.yaml": """modules:
  lib:
    exported: true
    rtl_src: [lib.sv]
    deps: {local: [helper]}
  helper:
    defines:
      - {def: LIB_SIM, when: SIM}
      - {def: LIB_TRACE, when: TRACE}
      - {def: PARENT_TARGET, when: PARENT}
    rtl_src:
      - {path: model.sv, when: SIM}
""",
            "lib.sv": "",
            "model.sv": "",
        },
    )
    workspace.add(library)
    recipe = write_rtl_recipe(
        tmp_path / "consumer",
        Ref("ip.consumer/1.0"),
        '    requires_packages = ("ip.library/1.0",)\n',
    )
    return catalog, locked_recipe(catalog, recipe), recipe.with_name("modules.yaml")


@pytest.mark.parametrize(
    ("target_field", "names", "defines"),
    [
        pytest.param("", ("model.sv", "lib.sv"), ("LIB_SIM", "LIB_TRACE"), id="defaults"),
        pytest.param(", targets: [SIM]", ("model.sv", "lib.sv"), ("LIB_SIM",), id="override"),
        pytest.param(", targets: []", ("lib.sv",), (), id="empty-override"),
    ],
)
def test_external_import_targets_apply_to_its_local_dependencies(
    target_library_project: tuple[Catalog, PackageRecipe, Path],
    target_field: str,
    names: tuple[str, ...],
    defines: tuple[str, ...],
) -> None:
    catalog, project, manifest = target_library_project
    manifest.write_text(
        "modules:\n"
        "  top:\n"
        f"    deps: {{external: [{{name: ip.library, imports: [lib]{target_field}}}]}}\n"
    )

    sources = source_list(catalog, project, "top", targets=["PARENT"])

    assert tuple(path.name for path in sources.files) == names
    assert sources.defines == defines


@pytest.mark.parametrize("exclude_macros", [False, True])
@pytest.mark.parametrize(
    ("targets", "compatible"),
    [
        pytest.param("[TRACE, SIM, SIM]", True, id="equal-target-set"),
        pytest.param("[TRACE]", False, id="conflicting-target-set"),
    ],
)
def test_same_external_module_must_use_one_target_set_across_branches(
    target_library_project: tuple[Catalog, PackageRecipe, Path],
    targets: str,
    compatible: bool,
    exclude_macros: bool,
) -> None:
    catalog, project, manifest = target_library_project
    manifest.write_text(f"""modules:
  top: {{deps: {{local: [one, two]}}}}
  one: {{deps: {{external: [{{name: ip.library, imports: [lib]}}]}}}}
  two: {{deps: {{external: [{{name: library, imports: [lib], targets: {targets}}}]}}}}
""")

    if compatible:
        sources = source_list(catalog, project, "top", exclude_macros=exclude_macros)
        assert tuple(path.name for path in sources.files) == ("model.sv", "lib.sv")
        assert sources.defines == ("LIB_SIM", "LIB_TRACE")
    else:
        with pytest.raises(InvalidPackage, match="was requested with different targets") as error:
            source_list(catalog, project, "top", exclude_macros=exclude_macros)
        assert "['SIM', 'TRACE'] and ['TRACE']" in str(error.value)


def test_qualified_imports_disambiguate_components_with_the_same_name(
    local_workspace: tuple[Catalog, Workspace], tmp_path: Path
) -> None:
    catalog, workspace = local_workspace
    for namespace in ("alpha", "beta"):
        library = tmp_path / namespace
        write_rtl_recipe(library, Ref(f"{namespace}.util/1.0"))
        write_files(
            library,
            {
                "modules.yaml": "modules: {common: {exported: true, rtl_src: [common.sv]}}\n",
                "common.sv": "",
            },
        )
        workspace.add(library)
    recipe = write_rtl_recipe(
        tmp_path / "consumer",
        Ref("ip.consumer/1.0"),
        '    requires_packages = ("alpha.util/1.0", "beta.util/1.0")\n',
    )
    recipe.with_name("modules.yaml").write_text("""modules:
  qualified:
    deps:
      external:
        - {name: beta.util, imports: [common]}
        - {name: alpha.util, imports: [common]}
  ambiguous: {deps: {external: [{name: util, imports: [common]}]}}
""")
    project = locked_recipe(catalog, recipe)

    assert source_list(catalog, project, "qualified").files == (
        tmp_path.resolve() / "beta/common.sv",
        tmp_path.resolve() / "alpha/common.sv",
    )
    with pytest.raises(InvalidPackage, match="one direct RTL dependency 'util'"):
        source_list(catalog, project, "ambiguous")


def test_nested_external_import_only_uses_each_components_direct_dependencies(
    local_workspace: tuple[Catalog, Workspace], tmp_path: Path
) -> None:
    catalog, workspace = local_workspace
    leaf = tmp_path / "leaf"
    write_rtl_recipe(leaf, Ref("ip.leaf/1.0"))
    write_files(
        leaf,
        {
            "modules.yaml": "modules: {core: {exported: true, rtl_src: [core.sv]}}\n",
            "core.sv": "",
        },
    )
    workspace.add(leaf)
    bridge = tmp_path / "bridge"
    write_rtl_recipe(
        bridge,
        Ref("ip.bridge/1.0"),
        '    requires_packages = ("ip.leaf/1.0",)\n',
    )
    (bridge / "modules.yaml").write_text("""modules:
  link:
    exported: true
    deps: {external: [{name: ip.leaf, imports: [core]}]}
""")
    workspace.add(bridge)
    recipe = write_rtl_recipe(
        tmp_path / "consumer",
        Ref("ip.consumer/1.0"),
        '    requires_packages = ("ip.bridge/1.0",)\n',
    )
    recipe.with_name("modules.yaml").write_text("""modules:
  valid: {deps: {external: [{name: ip.bridge, imports: [link]}]}}
  invalid: {deps: {external: [{name: ip.leaf, imports: [core]}]}}
""")
    project = locked_recipe(catalog, recipe)

    assert source_list(catalog, project, "valid").files == (leaf.resolve() / "core.sv",)
    with pytest.raises(InvalidPackage, match=r"one direct RTL dependency 'ip\.leaf'"):
        source_list(catalog, project, "invalid")
