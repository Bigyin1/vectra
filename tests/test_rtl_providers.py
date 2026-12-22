"""Exercise the provider API with two independent published data formats."""

from pathlib import Path

import pytest
from vectra_rtl import BuildContext, RtlInputs, RtlResolver, RtlSelection, rtl, source_list
from vectra_rtl.context import RtlInputContext

from examples.analog import BehavioralModel, Spice
from examples.analog.rtl import AnalogModels
from tests.fixture_git import write_files
from tests.helpers import locked_recipe, write_rtl_recipe
from tests.operation_trace import trace_operations
from tests.sandbox import Sandbox
from vectra._internal.packages.metadata import InterfaceData
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref
from vectra.testing import LocalServer


class IncompatibleModel(BehavioralModel):
    id = BehavioralModel.id
    version = "2.0"


class NewAdapter(AnalogModels):
    interface = IncompatibleModel


class TrackingModels(AnalogModels):
    def sources(self, model: BehavioralModel, *, target: str, context: BuildContext) -> RtlInputs:
        assert target == "behavioral"
        assert context["mode"] == "fast"
        return super().sources(model, target=target, context=context)


@pytest.mark.conan_remote
def test_external_provider(conan_server: LocalServer, tmp_path: Path) -> None:
    producer = Catalog(conan_server.configure(tmp_path / "producer"))
    vendor = tmp_path / "vendor"
    write_files(
        vendor,
        {
            "conanfile.py": """from examples.analog import PllRecipe

class Pll(PllRecipe):
    name = "analog-pll"
    version = "1.0"
""",
            "pll.sv": "module pll; endmodule",
            "pll.sp": ".subckt pll out\n.ends",
        },
    )
    release = producer.prepare(locked_recipe(producer, vendor / "conanfile.py")).publish()
    assert set(release.interfaces) == {BehavioralModel.id, Spice.id}
    root = tmp_path / "consumer"
    path = write_rtl_recipe(root, Ref("chip/1.0"), '    requires = ("analog-pll/1.0",)\n')
    write_files(
        root,
        {
            "top.sv": "module chip; pll p(); endmodule",
            "sources.yaml": """filesets: {rtl: {add: [top.sv]}}
targets:
  sim: {filesets: [rtl], dependency_targets: {analog-pll: behavioral}}
  default: {filesets: [rtl]}
""",
        },
    )
    reader = Catalog(conan_server.configure(tmp_path / "consumer-home"))
    project = locked_recipe(reader, path)
    with trace_operations() as trace:
        assert source_list(reader, project).files == (root / "top.sv",)
        with pytest.raises(
            InvalidPackage, match=r"Incompatible interface example\.analog\.behavioral"
        ):
            source_list(reader, project, resolver=RtlResolver(providers=(NewAdapter(),)))
        with pytest.raises(InvalidPackage, match="Multiple RTL providers for analog-pll"):
            source_list(
                reader, project, resolver=RtlResolver(providers=(AnalogModels(), TrackingModels()))
            )
    assert trace.package_downloads == 0
    inputs = source_list(
        reader,
        project,
        target="sim",
        context=BuildContext(mode="fast"),
        resolver=RtlResolver(providers=(TrackingModels(),)),
    )
    assert [path.name for path in inputs.files] == ["pll.sv", "top.sv"]
    assert inputs.files_for(release.ref) == inputs.files[:1]
    assert inputs.files[0].read_text() == "module pll; endmodule"
    assert Spice(reader.get(release.ref)).circuit.read_text().startswith(".subckt")


class RoutingModels(TrackingModels):
    def select_target(
        self, model: BehavioralModel, *, target: str, context: BuildContext
    ) -> RtlSelection:
        assert target == "sim" and context["mode"] == "fast"
        assert model.ref.package_name == "analog-pll"
        return RtlSelection("behavioral", "default", {"helper": "sim"}, fixed_top="pll")


class ModelNames(AnalogModels):
    metadata_only = True

    def sources(self, model: BehavioralModel, *, target: str, context: BuildContext) -> RtlInputs:
        assert target == "default" and not context
        assert model.has_output("behavioral-model")
        return RtlInputs(blackboxes=("pll",))


@pytest.mark.conan_remote
def test_external_project_routes_to_native_child(conan_server: LocalServer, tmp_path: Path) -> None:
    env = Sandbox(conan_server, tmp_path / "producer")
    env.publish(
        env.package(
            Ref("helper/1.0"),
            sources={
                "helper.sv": "module helper; endmodule",
                "sources.yaml": (
                    "filesets: {rtl: {add: [helper.sv]}}\ntargets: {sim: {filesets: [rtl]}}"
                ),
            },
        )
    )
    project = tmp_path / "vendor"
    write_files(
        project,
        {
            "conanfile.py": """from examples.analog import PllRecipe
class Analog(PllRecipe):
    name = "analog-pll"
    version = "1.0"
    requires = ("helper/1.0",)
""",
            "pll.sv": "module pll; helper h(); endmodule",
            "pll.sp": ".subckt pll out\n.ends",
        },
    )
    recipe = locked_recipe(env.catalog, project / "conanfile.py")
    execution = env.catalog.prepare(recipe)
    release = execution.publish()
    reader = env.new_catalog()
    policy = RtlResolver(
        providers=(NewAdapter(), RoutingModels()),
        choose=lambda _package, candidates, context: candidates[
            1 if context["mode"] == "fast" else 0
        ],
    )
    for root in (recipe, release.ref):
        inputs = source_list(
            reader, root, target="sim", context=BuildContext(mode="fast"), resolver=policy
        )
        assert [p.name for p in inputs.files] == ["helper.sv", "pll.sv"]
        assert inputs.tops == ("pll",)
        assert inputs.target == "behavioral"
    ctx = execution.context
    assert ctx.package.interface(BehavioralModel).model == project / "pll.sv"
    assert rtl.sources(ctx, resolver=RtlResolver(providers=(AnalogModels(),))).files == (
        project / "pll.sv",
    )
    with pytest.raises(InvalidPackage, match="not a candidate"):
        source_list(
            reader,
            release.ref,
            resolver=RtlResolver(providers=policy.providers, choose=lambda *_args: AnalogModels()),
        )


@pytest.mark.conan_remote
def test_transparent_package_and_per_provider_downloads(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "producer")
    hybrid = env.package(
        Ref("vendor/1.0"),
        sources={"secret.txt": "unused source"},
        files={"pll.sv": "module pll; endmodule"},
    )
    hybrid.interfaces = {
        BehavioralModel.id: InterfaceData(version="1.0", artifacts={"behavioral-model": "pll.sv"})
    }
    leaf = env.publish(hybrid)
    wrapper = env.publish(
        env.package(Ref("wrapper/1.0"), files={"other.dat": "unused"}), dependencies=(leaf.ref,)
    )
    path = write_rtl_recipe(
        tmp_path / "project", Ref("chip/1.0"), '    requires = ("wrapper/1.0",)\n'
    )
    (path.parent / "sources.yaml").write_text("{}")
    reader = env.new_catalog()
    ctx = reader.prepare(locked_recipe(reader, path)).context
    with trace_operations() as trace:
        assert not rtl.sources(ctx, resolver=RtlResolver(providers=(AnalogModels(),))).files
        names = rtl.sources(
            ctx,
            resolver=RtlResolver(
                providers=(ModelNames(),), traverse_unknown=lambda p: p.ref == wrapper.ref
            ),
        )
        assert names.blackboxes == ("pll",)
        assert trace.package_downloads == trace.source_clones == trace.installs == 0
    policy = RtlResolver(
        providers=(AnalogModels(),), traverse_unknown=lambda p: p.ref == wrapper.ref
    )
    with trace_operations() as fetch:
        inputs = rtl.sources(ctx, resolver=policy)
        assert [p.name for p in inputs.files] == ["pll.sv"]
        assert inputs.dependencies == (leaf.ref,)
        assert fetch.downloaded_packages == ("vendor",)
        assert fetch.source_clones == 0
    with trace_operations() as repeat:
        assert rtl.sources(ctx, resolver=policy) == inputs
        assert not repeat.commands


@pytest.mark.conan_remote
def test_design_input_uses_external_provider_without_stub_flow(
    conan_server: LocalServer, tmp_path: Path
) -> None:
    env = Sandbox(conan_server, tmp_path / "producer")
    pll = env.package(Ref("pll/1.0"), files={"behavior.sv": "module pll; endmodule"})
    pll.interfaces = {
        BehavioralModel.id: InterfaceData(
            version="1.0", artifacts={"behavioral-model": "behavior.sv"}
        )
    }
    env.publish(pll)
    env.publish(env.package(Ref("scripts/1.0"), files={"build.tcl": "run"}))
    path = tmp_path / "conanfile.py"
    reader = env.new_catalog()

    def write_recipe(pll_group: str, script_group: str) -> None:
        path.write_text(f"""from examples.analog.rtl import AnalogModels
from vectra.api.recipes import Input, PackageRecipe
from vectra.api.runtime import Package
from vectra_rtl import RtlResolver
from vectra_rtl.context import RtlInputContext

class Tool(RtlInputContext):
    design_group = "model"
    rtl_target = "sim"
    resolver = RtlResolver(providers=(AnalogModels(),))

class Recipe(PackageRecipe):
    name = "tool"
    version = "1.0"
    context_type = Tool

    @classmethod
    def resolve_inputs(cls):
        yield Input("pll/1.0", Package, "build", group="{pll_group}")
        yield Input("scripts/1.0", Package, "build", group="{script_group}")
""")

    write_recipe("model", "support")
    recipe = locked_recipe(reader, path)
    with trace_operations() as trace:
        ctx = reader.prepare(recipe, expected=RtlInputContext).context
        assert ctx.design.ref.package_name == "pll"
        assert trace.package_downloads == 0
        sources = ctx.rtl_sources
        assert sources.target == "sim"
        assert [p.name for p in sources.files] == ["behavior.sv"]
        assert trace.downloaded_packages == ("pll",)
    with trace_operations() as repeat:
        assert ctx.rtl_sources is sources
        assert not repeat.commands
    for group, message in (("model", "exactly one input"), ("support", "No RTL provider")):
        write_recipe(group, "model")
        with pytest.raises(InvalidPackage, match=message):
            reader.prepare(locked_recipe(reader, path))
