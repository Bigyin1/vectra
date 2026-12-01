"""Run with ``uv run python -m examples.conan_macro`` using a local Conan server."""

from pathlib import Path
from tempfile import TemporaryDirectory

from vectra.api.records import Ref
from vectra.api.rtl import macro_artifacts, source_list
from vectra.testing import environment


def main() -> None:
    with (
        TemporaryDirectory(prefix="vectra-example-") as temporary,
        environment(Path(temporary)) as sandbox,
    ):
        cpu = sandbox.package(
            Ref("demo.cpu/1.0"),
            sources={
                "module.yaml": "modules: {cpu: {exported: true, rtl_src: [cpu.sv]}}\n",
                "cpu.sv": "module cpu; endmodule\n",
            },
        )
        cpu.payload = {"rtl": {"kind": "hard-macro", "top": "cpu", "targets": []}}
        rtl = sandbox.publish(cpu)
        sandbox.publish(
            sandbox.package(
                Ref("demo.cpu.be.lib-lef/1.0"),
                files={"cpu.lib": "library(cpu) {}\n", "cpu.lef": "MACRO cpu\nEND cpu\n"},
            ),
            dependencies=(rtl.ref,),
        )
        project = sandbox.root / "soc"
        project.mkdir()
        (project / "conanfile.py").write_text(
            "from vectra.api.recipes import RtlRecipe\n"
            "class Soc(RtlRecipe):\n"
            '    name = "demo.soc"\n'
            '    version = "1.0"\n'
            '    requires_packages = ("demo.cpu/1.0",)\n'
        )
        (project / "module.yaml").write_text(
            "modules: {soc: {deps: {external: [{name: demo.cpu, imports: [cpu]}]}}}\n"
        )
        reader = sandbox.new_catalog()
        sources = source_list(
            reader, reader.read_recipe(project / "conanfile.py"), "soc", exclude_macros=True
        )
        for artifact in macro_artifacts(reader, sources, "lib-lef"):
            print(artifact.ref, sorted(artifact.files))


if __name__ == "__main__":
    main()
