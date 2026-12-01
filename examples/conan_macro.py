"""Run with ``uv run python -m examples.conan_macro`` using a local Conan server."""

from pathlib import Path
from tempfile import TemporaryDirectory

from coreref.api.records import Ref
from coreref.api.rtl import macro_artifacts, source_list
from coreref.testing import environment


def main() -> None:
    with (
        TemporaryDirectory(prefix="coreref-example-") as temporary,
        environment(Path(temporary)) as sandbox,
    ):
        cpu = sandbox.package(
            Ref("demo.cpu/1.0"),
            sources={
                "module.yaml": "modules: {cpu: {exported: true, rtl_src: [cpu.sv]}}\n",
                "cpu.sv": "module cpu; endmodule\n",
            },
        )
        cpu.payload = {"rtl": {"kind": "hard-macro", "top": "cpu"}}
        rtl = sandbox.publish(cpu)
        sandbox.publish(
            sandbox.package(
                Ref("demo.cpu.be.lib-lef/1.0"),
                files={"cpu.lib": "library(cpu) {}\n", "cpu.lef": "MACRO cpu\nEND cpu\n"},
            ),
            dependencies=(rtl.ref,),
        )
        project = sandbox.project(Ref("demo.soc/1.0"), dependencies=(rtl.ref,))
        (project.path.parent / "module.yaml").write_text(
            "modules: {soc: {deps: {external: [{name: demo.cpu, imports: [cpu]}]}}}\n"
        )
        reader = sandbox.new_catalog()
        sources = source_list(reader, project, "soc", exclude_macros=True)
        for artifact in macro_artifacts(reader, sources, "lib-lef"):
            print(artifact.ref, sorted(artifact.files))


if __name__ == "__main__":
    main()
