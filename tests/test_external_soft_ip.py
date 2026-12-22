"""Stub Flow consumes ordinary RTL without installing the publisher's Python flow."""

import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest
from vectra_rtl import RtlSources
from vectra_rtl.context import RtlContext
from vectra_stub_flow.rtl.policy import PHYSICAL_RTL

from tests.fixture_git import git_repository, git_upstream, write_files
from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.packages.metadata import InterfaceData
from vectra.api.errors import Conflict, InvalidPackage
from vectra.api.records import Ref
from vectra.testing import LocalServer

pytestmark = pytest.mark.conan_remote

_VENDOR_FLOW = """from vectra.api.recipes import Input
from vectra.api.runtime import Interface, GitSources, Package
from vectra_rtl.recipes import RtlRecipe

class VendorRtl(Interface):
    id = "vectra.rtl"
    version = "1.4"
    source = GitSources()

class VendorRecipe(RtlRecipe):
    result = VendorRtl
    tags = ("vendor.peripheral",)

    @classmethod
    def resolve_inputs(cls):
        yield Input("vendor-fifo/1.0", Package, "runtime", group="logic")
        yield Input("vendor-generator/1.0", Package, "build")
        yield Input("vendor-check/1.0", Package, "dev", pin=True)
"""

_PUBLISH = """import sys
from pathlib import Path

sys.path[:0] = sys.argv[1:3]
from tests.helpers import locked_recipe
from vectra.api.catalog import Catalog

catalog = Catalog(sys.argv[3])
recipe = locked_recipe(catalog, Path(sys.argv[4]), commit=True)
catalog.prepare(recipe).publish()
"""


def _publish_uart(server: LocalServer, root: Path) -> None:
    tools = root / "producer-only"
    write_files(tools, {"vendor_uart_flow.py": _VENDOR_FLOW})
    uart = git_repository(
        root / "uart",
        {
            "conanfile.py": """from vendor_uart_flow import VendorRecipe

class Uart(VendorRecipe):
    name = "vendor-uart"
    version = "2.1"
""",
            "uart.sv": "module uart; fifo f(); endmodule",
            "sources.yaml": """filesets: {rtl: {add: [uart.sv]}}
targets: {default: {filesets: [rtl]}}
""",
        },
    )
    git_upstream(uart, root / "uart.git")
    home = server.configure(root / "vendor-home")
    subprocess.run(  # noqa: S603 - isolated interpreter, owned local Conan registry
        [
            sys.executable,
            "-I",
            "-c",
            _PUBLISH,
            tools,
            Path(__file__).resolve().parents[1],
            home,
            uart / "conanfile.py",
        ],
        check=True,
        timeout=30,
    )
    assert find_spec("vendor_uart_flow") is None


def _publish_fifo(env: Sandbox, *, version: str = "1.0", interface: str = "1.0") -> None:
    item = env.package(
        Ref(f"vendor-fifo/{version}"), files={"rtl/fifo.sv": "module fifo; endmodule"}
    )
    item.interfaces = {RtlSources.id: InterfaceData(version=interface)}
    env.publish(item)


def _consumer(directory: Path, *refs: str) -> Path:
    inputs = ", ".join(f"Rtl({ref!r})" for ref in refs)
    return write_files(
        directory,
        {
            "conanfile.py": f"""from vectra_stub_flow import HardMacro
from vectra_stub_flow.inputs import Rtl

class Soc(HardMacro.RtlRecipe):
    name = "soc--rtl"
    version = "1.0"
    inputs = ({inputs},)
""",
            "soc.sv": "module soc; uart u(); endmodule",
            "sources.yaml": """filesets: {rtl: {add: [soc.sv]}}
targets: {synth: {filesets: [rtl], tops: [soc]}}
""",
        },
    )["conanfile.py"]


@pytest.fixture
def external_uart(conan_server: LocalServer, tmp_path: Path) -> Sandbox:
    env = Sandbox(conan_server, tmp_path / "registry")
    _publish_fifo(env)
    for name in ("vendor-generator", "vendor-check"):
        env.publish(env.package(Ref(f"{name}/1.0"), files={"private.tcl": "run"}))
    _publish_uart(conan_server, tmp_path)
    return env


@pytest.mark.parametrize("direct_fifo", [False, True], ids=["transitive", "shared"])
def test_foreign_rtl_graph_and_private_inputs(
    external_uart: Sandbox, tmp_path: Path, *, direct_fifo: bool
) -> None:
    reader = external_uart.new_catalog()
    extra = ("vendor-fifo/1.0",) if direct_fifo else ()
    path = _consumer(tmp_path / "project", "vendor-uart/2.1", *extra)
    with trace_operations() as trace:
        recipe = locked_recipe(reader, path)
        ctx = reader.prepare(recipe, expected=RtlContext, dev=True).context
        assert not ctx.build_inputs and not ctx.dev_inputs
        assert trace.recipe_downloads == 2
        lock = recipe.lockfile.read_text()
        assert "vendor-generator" not in lock and "vendor-check" not in lock
        uart = ctx.dependencies.one(RtlSources, name="vendor-uart")
        assert uart.published_version == "1.4"
        children = ctx.dependencies.subgraph(uart)
        assert tuple(children) == ("vendor-fifo",)
        assert not children.group("logic")
        assert trace.package_downloads == trace.source_clones == 0
        inputs = ctx.sources(target="synth", resolver=PHYSICAL_RTL)
        assert [p.name for p in inputs.files] == ["fifo.sv", "uart.sv", "soc.sv"]
        assert trace.source_clones == 1
        assert sorted(trace.downloaded_packages) == ["vendor-fifo", "vendor-uart"]
    with trace_operations() as repeat:
        assert ctx.sources(target="synth") == inputs
        assert not repeat.commands


def test_foreign_runtime_version_conflict(external_uart: Sandbox, tmp_path: Path) -> None:
    _publish_fifo(external_uart, version="2.0")
    path = _consumer(tmp_path / "project", "vendor-uart/2.1", "vendor-fifo/2.0")
    with trace_operations() as trace, pytest.raises(Conflict, match="vendor-fifo"):
        locked_recipe(external_uart.new_catalog(), path)
    assert trace.package_downloads == trace.source_clones == 0


def test_incompatible_external_rtl_rejected_before_download(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "registry")
    _publish_fifo(env, interface="2.0")
    reader = env.new_catalog()
    recipe = locked_recipe(reader, _consumer(tmp_path / "project", "vendor-fifo/1.0"))
    with (
        trace_operations() as trace,
        pytest.raises(
            InvalidPackage,
            match=r"Incompatible interface vectra.rtl.*vendor-fifo/1.0.*published 2.0",
        ),
    ):
        reader.prepare(recipe)
    assert trace.package_downloads == trace.source_clones == 0
