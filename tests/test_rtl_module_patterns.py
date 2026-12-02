"""Resolve module file patterns and target conditions through the RTL API."""

from pathlib import Path

import pytest

from tests.helpers import locked_recipe, write_rtl_recipe
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import PackageRecipe
from vectra.api.records import Ref
from vectra.api.rtl import source_list
from vectra.testing.configuration import configured_home


@pytest.fixture
def project_root(tmp_path: Path) -> Path:
    return tmp_path / "project"


@pytest.fixture
def rtl_project(tmp_path: Path, project_root: Path) -> tuple[Catalog, PackageRecipe]:
    catalog = Catalog(configured_home(tmp_path / "conan"))
    recipe = write_rtl_recipe(project_root, Ref("ip.patterns/1.0"))
    return catalog, locked_recipe(catalog, recipe)


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("rtl/*.sv", ("rtl/rtl_a.sv", "rtl/rtl_b.sv", "rtl/rtl_long.sv")),
        ("rtl/rtl_?.sv", ("rtl/rtl_a.sv", "rtl/rtl_b.sv")),
        ("rtl/rtl_[ab].sv", ("rtl/rtl_a.sv", "rtl/rtl_b.sv")),
        (
            "rtl/**/*.sv",
            ("rtl/deep/nested.sv", "rtl/rtl_a.sv", "rtl/rtl_b.sv", "rtl/rtl_long.sv"),
        ),
        ("rtl/*.vhdl", ()),
    ],
)
def test_glob_expands_relative_to_module_file(
    rtl_project: tuple[Catalog, PackageRecipe],
    project_root: Path,
    pattern: str,
    expected: tuple[str, ...],
) -> None:
    block = project_root / "block"
    (block / "rtl/deep").mkdir(parents=True)
    (block / "modules.yaml").write_text(f"modules: {{top: {{rtl_src: ['{pattern}']}}}}\n")
    for path in ("rtl/rtl_b.sv", "rtl/rtl_long.sv", "rtl/deep/nested.sv", "rtl/rtl_a.sv"):
        (block / path).touch()
    (block / "rtl/not-a-file.sv").mkdir()

    catalog, recipe = rtl_project
    result = source_list(catalog, recipe, "top")

    assert result.files == tuple(block / path for path in expected)


def test_include_glob_accepts_directories_only(
    rtl_project: tuple[Catalog, PackageRecipe], project_root: Path
) -> None:
    (project_root / "modules.yaml").write_text("modules: {top: {incdirs: [{path: 'include/*'}]}}\n")
    (project_root / "include/z").mkdir(parents=True)
    (project_root / "include/a").mkdir()
    (project_root / "include/header.svh").touch()

    catalog, recipe = rtl_project
    result = source_list(catalog, recipe, "top")

    assert result.incdirs == (project_root / "include/a", project_root / "include/z")


@pytest.mark.parametrize("pattern", ["../outside/*.sv", "linked.sv", "linked.*"])
def test_relative_paths_must_remain_inside_component(
    rtl_project: tuple[Catalog, PackageRecipe],
    project_root: Path,
    tmp_path: Path,
    pattern: str,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    escaped = outside / "escaped.sv"
    escaped.touch()
    (project_root / "linked.sv").symlink_to(escaped)
    (project_root / "modules.yaml").write_text(f"modules: {{top: {{rtl_src: ['{pattern}']}}}}\n")

    catalog, recipe = rtl_project
    with pytest.raises(InvalidPackage, match="Source path escapes the source tree"):
        source_list(catalog, recipe, "top")


def test_absolute_paths_work_with_multiple_module_files(
    rtl_project: tuple[Catalog, PackageRecipe], project_root: Path, tmp_path: Path
) -> None:
    shared = tmp_path / "shared library"
    include = shared / "include"
    include.mkdir(parents=True)
    rtl = shared / "shared.sv"
    rtl.touch()
    block = project_root / "block"
    block.mkdir()
    (block / "local.sv").touch()
    (project_root / "local.sv").touch()
    (project_root / "modules.yml").write_text(f"""modules:
  top:
    deps: {{local: [helper]}}
    rtl_src: [local.sv, '{rtl}']
""")
    (block / "modules.yml").write_text(f"""modules:
  helper:
    rtl_src: [local.sv]
    incdirs: [{{path: '{include}'}}]
""")

    catalog, recipe = rtl_project
    result = source_list(catalog, recipe, "top")

    assert result.files == (block / "local.sv", project_root / "local.sv", rtl)
    assert result.incdirs == (include,)


def test_absolute_recursive_glob_respects_targets_and_orders_sources(
    rtl_project: tuple[Catalog, PackageRecipe], project_root: Path, tmp_path: Path
) -> None:
    shared = tmp_path / "shared"
    (shared / "nested").mkdir(parents=True)
    (shared / "z.sv").touch()
    (shared / "nested/a.sv").touch()
    (shared / "excluded.vhd").touch()
    (shared / "directory.sv").mkdir()
    (project_root / "modules.yml").write_text(f"""modules:
  top:
    model_src: [{{path: '{shared}/**/*.sv', when: SIM}}]
""")

    catalog, recipe = rtl_project
    assert not source_list(catalog, recipe, "top").files
    result = source_list(catalog, recipe, "top", targets=["SIM"])
    assert result.model_src == (shared / "nested/a.sv", shared / "z.sv")


def test_missing_absolute_literal_source_is_reported(
    rtl_project: tuple[Catalog, PackageRecipe], project_root: Path, tmp_path: Path
) -> None:
    (project_root / "modules.yml").write_text(f"""modules:
  top:
    pkg_src: ['{tmp_path / "missing.sv"}']
""")

    catalog, recipe = rtl_project
    with pytest.raises(InvalidPackage, match=r"Missing source path.*missing\.sv"):
        source_list(catalog, recipe, "top")


@pytest.mark.parametrize(("group", "path"), [("incdirs", "file.sv"), ("rtl_src", "directory")])
def test_literal_source_entry_requires_the_expected_file_kind(
    rtl_project: tuple[Catalog, PackageRecipe], project_root: Path, group: str, path: str
) -> None:
    (project_root / "modules.yaml").write_text(f"modules: {{top: {{{group}: ['{path}']}}}}\n")
    (project_root / "file.sv").touch()
    (project_root / "directory").mkdir()

    catalog, recipe = rtl_project
    with pytest.raises(InvalidPackage, match=rf"Missing source path.*{path}"):
        source_list(catalog, recipe, "top")


def test_module_file_rejects_removed_regex_field(
    rtl_project: tuple[Catalog, PackageRecipe], project_root: Path
) -> None:
    (project_root / "modules.yaml").write_text(
        "modules: {top: {rtl_src: [{regex: '.*[.]sv', when: SIM}]}}\n"
    )

    catalog, recipe = rtl_project
    with pytest.raises(InvalidPackage, match=r"(?s)Invalid RTL module file.*regex.*Extra inputs"):
        source_list(catalog, recipe, "top")


@pytest.mark.parametrize(
    ("targets", "default_precedence", "parenthesized"),
    [
        ((), False, False),
        (("SIM",), True, True),
        (("FPGA",), True, True),
        (("FPGA", "GATE"), False, False),
        (("SIM", "GATE"), True, False),
    ],
)
def test_when_target_precedence_and_parentheses(
    rtl_project: tuple[Catalog, PackageRecipe],
    project_root: Path,
    targets: tuple[str, ...],
    *,
    default_precedence: bool,
    parenthesized: bool,
) -> None:
    (project_root / "modules.yaml").write_text("""modules:
  top:
    rtl_src:
      - {path: logic.sv, when: 'SIM or FPGA and not GATE'}
      - {path: unavailable.sv, when: UNKNOWN}
    pkg_src:
      - {path: package.sv, when: '(SIM or FPGA) and not GATE'}
    model_src:
      - {path: model.sv, when: '(SIM or FPGA) and not GATE'}
    incdirs:
      - {path: include, when: '(SIM or FPGA) and not GATE'}
    defines:
      - {def: ENABLED, when: 'SIM or FPGA and not GATE'}
      - {def: WITHOUT_UNKNOWN, when: 'not UNKNOWN'}
""")
    for name in ("logic.sv", "package.sv", "model.sv"):
        (project_root / name).touch()
    (project_root / "include").mkdir()

    catalog, recipe = rtl_project
    result = source_list(catalog, recipe, "top", targets=targets)

    assert result.rtl_src == ((project_root / "logic.sv",) if default_precedence else ())
    assert result.defines == (
        ("ENABLED", "WITHOUT_UNKNOWN") if default_precedence else ("WITHOUT_UNKNOWN",)
    )
    assert result.pkg_src == ((project_root / "package.sv",) if parenthesized else ())
    assert result.model_src == ((project_root / "model.sv",) if parenthesized else ())
    assert result.incdirs == ((project_root / "include",) if parenthesized else ())


@pytest.mark.parametrize(
    "condition", ["", "SIM and", "True", "SIM == FPGA", "SIM.attr", "SIM | FPGA"]
)
def test_when_rejects_expressions_outside_target_language(
    rtl_project: tuple[Catalog, PackageRecipe], project_root: Path, condition: str
) -> None:
    (project_root / "modules.yaml").write_text(
        f"modules: {{top: {{defines: [{{def: FLAG, when: '{condition}'}}]}}}}\n"
    )

    catalog, recipe = rtl_project
    with pytest.raises(InvalidPackage, match=r"Invalid target condition .* in .*modules.yaml"):
        source_list(catalog, recipe, "top", targets=("SIM",))
