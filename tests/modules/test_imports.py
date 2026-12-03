"""Check schema and cross-component selection independently of release resolution."""

import json
import os
from pathlib import Path

import pytest
from module_file import ModuleError, _ModuleFile
from source_list import Component, source_list


def _component(root: Path, name: str, declaration: str, **configuration: object) -> Component:
    directory = root / name
    directory.mkdir()
    (directory / "modules.yml").write_text(declaration, encoding="utf-8")
    (directory / "source.sv").touch()
    return Component.model_validate(
        {
            "identity": name,
            "name": name,
            "root": directory,
            "kind": "soft-ip",
            **configuration,
        }
    )


def test_editor_schema_matches_parser() -> None:
    default = Path(__file__).resolve().parents[2] / "schemas/modules.schema.json"
    schema = Path(os.environ.get("MODULES_SCHEMA", default))
    assert json.loads(schema.read_text(encoding="utf-8")) == _ModuleFile.model_json_schema()


def test_macro_model_can_be_excluded_while_shared_soft_ip_remains(tmp_path: Path) -> None:
    library = _component(
        tmp_path, "acme.lib", "modules: {helper: {exported: true, rtl_src: [source.sv]}}"
    )
    memory = _component(
        tmp_path,
        "mem",
        """modules:
  ram:
    exported: true
    rtl_src: [source.sv]
    defines: [{def: RAM_CONFIG, when: FIXED}]
    deps: {external: [{name: acme.lib, imports: [helper]}]}
""",
        top="ram",
        kind="compiled-memory",
        targets=["FIXED"],
        dependencies={"lib": library},
    )
    root = _component(
        tmp_path,
        "soc",
        """modules:
  soc:
    rtl_src: [source.sv]
    deps:
      external:
        - {name: mem, imports: [ram]}
        - {name: lib, imports: [helper]}
""",
        dependencies={"mem": memory, "lib": library},
    )

    simulation = source_list(root, "soc")
    assert simulation.files == (
        library.root / "source.sv",
        memory.root / "source.sv",
        root.root / "source.sv",
    )
    assert simulation.defines == ("RAM_CONFIG",)
    lint = source_list(root, "soc", exclude_macros=True)
    assert lint.files == (library.root / "source.sv", root.root / "source.sv")
    assert lint.macros == simulation.macros == (memory.identity,)
    with pytest.raises(ModuleError, match="fixes RTL top"):
        source_list(memory, "ram", targets=frozenset())


def test_import_rejects_conflicting_targets_through_aliases(tmp_path: Path) -> None:
    library = _component(tmp_path, "lib", "modules: {helper: {exported: true}}", targets=["SIM"])
    root = _component(
        tmp_path,
        "soc",
        """modules:
  soc:
    deps:
      external:
        - {name: implicit, imports: [helper]}
        - {name: explicit, imports: [helper], targets: []}
""",
        dependencies={"implicit": library, "explicit": library},
    )
    with pytest.raises(ModuleError, match="requested with different targets"):
        source_list(root, "soc")


def test_import_requires_an_exported_module(tmp_path: Path) -> None:
    library = _component(tmp_path, "lib", "modules: {helper: {}}")
    root = _component(
        tmp_path,
        "soc",
        "modules: {soc: {deps: {external: [{name: lib, imports: [helper]}]}}}",
        dependencies={"lib": library},
    )
    with pytest.raises(ModuleError, match="not exported"):
        source_list(root, "soc")


def test_module_cycle_is_reported(tmp_path: Path) -> None:
    root = _component(
        tmp_path,
        "soc",
        "modules: {soc: {deps: {local: [helper]}}, helper: {deps: {local: [soc]}}}",
    )
    with pytest.raises(ModuleError, match="module dependency cycle"):
        source_list(root, "soc")
