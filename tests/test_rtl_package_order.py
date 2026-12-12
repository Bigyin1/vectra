"""Conservative SystemVerilog package ordering around preprocessor directives."""

from dataclasses import replace
from pathlib import Path

import pytest

from tests.fixture_git import write_files
from vectra._internal.rtl.package_order import order_sources
from vectra.api.errors import InvalidPackage
from vectra.api.rtl import SourceList
from vectra.api.single_unit import order_single_unit


@pytest.mark.parametrize(
    "body",
    [
        "`ifdef FLAG\nimport pkg::*;\n`endif",
        "`ifndef FLAG\nimport pkg::*;\n`endif",
        "`ifdef FLAG\n`else\nimport pkg::*;\n`endif",
        "`ifdef FLAG\n`elsif ALTERNATE\nimport pkg::*;\n`endif",
    ],
)
def test_conditional_package_references_affect_order(tmp_path: Path, body: str) -> None:
    declarations = {
        "consumer.sv": f"module consumer;\n{body}\nendmodule\n",
        "provider.sv": "package pkg; endpackage\n",
    }
    write_files(tmp_path, declarations)
    consumer, provider = (tmp_path / name for name in declarations)

    assert order_sources((consumer, provider)) == ((provider, consumer), (provider,))


def _conditional_cycle(tmp_path: Path) -> tuple[Path, ...]:
    declarations = {
        "top.sv": "module top; import second::*; endmodule\n",
        "second.sv": "package second; import first::*; endpackage\n",
        "first.sv": """\
package first;
`ifdef USE_SECOND
  import second::*;
`endif
endpackage
""",
    }
    write_files(tmp_path, declarations)
    return tuple(tmp_path / name for name in declarations)


def test_conditional_package_reference_can_create_a_cycle(tmp_path: Path) -> None:
    with pytest.raises(InvalidPackage, match="Cycle between SystemVerilog package files"):
        order_sources(_conditional_cycle(tmp_path))


def test_single_unit_package_sort_follows_only_the_active_branch(tmp_path: Path) -> None:
    pytest.importorskip("pyslang")
    files = _conditional_cycle(tmp_path)
    inputs = SourceList(files, "synth", tops=("top",), single_unit=True)
    assert order_single_unit(inputs, packages_only=True).files == files[::-1]

    enabled = replace(inputs, defines=("USE_SECOND",))
    with pytest.raises(InvalidPackage, match="Cycle in single-unit order"):
        order_single_unit(enabled, packages_only=True)


@pytest.mark.parametrize("directive", ["`define WIDTH 8", "`undef WIDTH"])
def test_package_reorder_across_a_macro_header_warns_and_keeps_source_order(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, directive: str
) -> None:
    declarations = {
        "dependent.sv": "package dependent; import provider::*; endpackage\n",
        "config.svh": f"{directive}\n",
        "provider.sv": "package provider; endpackage\n",
    }
    write_files(tmp_path, declarations)
    files = tuple(tmp_path / name for name in declarations)

    assert order_sources(files) == (files, (files[0], files[2]))
    assert caplog.messages == [
        "Keeping the declared RTL source order because sorting packages would cross a "
        f"header with a `define or `undef directive in {tmp_path / 'config.svh'}"
    ]


def test_comments_and_strings_do_not_make_a_header_a_macro_barrier(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    declarations = {
        "user.sv": "module user; import pkg::*; endmodule\n",
        "header.svh": '/* `define WIDTH 8 */\nlocalparam string LABEL = "`undef WIDTH";\n',
        "pkg.sv": "package pkg; endpackage\n",
    }
    write_files(tmp_path, declarations)
    files = tuple(tmp_path / name for name in declarations)

    assert order_sources(files) == ((files[2], files[0], files[1]), (files[2],))
    assert caplog.messages == []
