"""Structural contracts and consumer-selected interface compatibility."""

from pathlib import Path

import pytest
from typing_extensions import assert_type

from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from vectra.api.catalog import Catalog
from vectra.api.errors import InvalidPackage
from vectra.api.recipes import Input
from vectra.api.runtime import Artifact, Interface, Metadata, Package
from vectra.testing import LocalServer


class Timing(Interface):
    id = "test.timing"
    version = "2.0"
    liberty = Artifact("shared")
    corner = Metadata(str)


class Layout(Interface):
    id = "test.layout"
    version = "1.0"
    abstract = Artifact("shared")
    corner = Metadata(int)


class Chip(Package):
    timing = Timing.bind()
    layout = Layout.bind()


class ConsumerTiming(Interface):
    id = "test.timing"
    version = "3.0"
    data = Artifact("shared")
    corner = Metadata(str)

    @classmethod
    def accepts_version(cls, version: str) -> bool:
        return version in ("2.0", "3.0")


class ObsoleteLayout(Layout):
    id = "test.layout"
    version = "0.5"


class Consumer(Package):
    libraries = ConsumerTiming.bind()


class Unsupported(Consumer):
    physical = ObsoleteLayout.bind()


def test_contract_declarations(tmp_path: Path) -> None:
    with pytest.raises(InvalidPackage, match="Duplicate interface"):

        class Invalid(Package):
            first = Timing.bind()
            second = ConsumerTiming.bind()

    with pytest.raises(InvalidPackage, match="nested interfaces"):

        class Nested(Interface):
            nested = Layout.bind()

    with pytest.raises(InvalidPackage, match="Conflicting artifact"):
        Chip.create(
            timing={"liberty": tmp_path / "a", "corner": "ss"},
            layout={"abstract": tmp_path / "b", "corner": 3},
        )
    with pytest.raises(InvalidPackage, match="hide an inherited"):
        type("Shadow", (Chip,), {"timing": None})
    with pytest.raises(InvalidPackage, match="Unknown bindings"):
        Chip.create(extra={})
    with pytest.raises(InvalidPackage, match="Expected fields"):
        Chip.create(timing=tmp_path)
    with pytest.raises(InvalidPackage, match="Declare fields"):
        type("InvalidField", (Package,), {"item": Artifact()})
    with pytest.raises(InvalidPackage, match="Reserved"):
        type("InvalidName", (Package,), {"file": Layout.bind()})
    with pytest.raises(InvalidPackage, match="Declare id"):
        type("Old", (Package,), {"schema_id": "obsolete"})
    with pytest.raises(InvalidPackage, match="inherit_pins"):
        Input("cells/1.0", Timing, "runtime", inherit_pins=True)


def _publish_chip(conan_server: LocalServer, tmp_path: Path) -> None:
    producer = Catalog(conan_server.configure(tmp_path / "producer"))
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.test_interfaces import Chip
from vectra.api.recipes import PackageRecipe

class Recipe(PackageRecipe):
    name = "cells"
    version = "1.0"
    result = Chip
""")
    artifact = tmp_path / "cells.dat"
    artifact.write_text("shared")
    result = Chip.create(
        timing={"liberty": artifact, "corner": "ss"}, layout={"abstract": artifact, "corner": 3}
    )
    release = producer.prepare(locked_recipe(producer, path)).publish(result)
    assert release.file_names == ("cells.dat",)
    assert set(release.interfaces) == {"test.timing", "test.layout"}
    schema = release.interfaces[Timing.id].metadata_schema
    required = schema["required"]
    assert isinstance(required, tuple) and "corner" in required
    assert Chip(release).layout.corner == 3


@pytest.mark.conan_remote
def test_independent_composite_reader(conan_server: LocalServer, tmp_path: Path) -> None:
    _publish_chip(conan_server, tmp_path)
    consumer = Catalog(conan_server.configure(tmp_path / "reader"))
    root = tmp_path / "consumer"
    root.mkdir()
    recipe = root / "conanfile.py"
    recipe.write_text("""from tests.test_interfaces import Consumer
from vectra.api.recipes import Input,PackageRecipe

class Recipe(PackageRecipe):
    name = "chip"
    version = "1.0"
    @classmethod
    def resolve_inputs(cls):
        yield Input("cells/1.0",Consumer,"runtime")
""")
    deps = consumer.prepare(locked_recipe(consumer, recipe)).context.dependencies
    with trace_operations() as trace:
        item = deps["cells"]
        assert item.has_interface(ObsoleteLayout)
        with pytest.raises(InvalidPackage, match=r"test\.layout"):
            deps.all(Unsupported)
        with pytest.raises(InvalidPackage, match=r"test\.layout"):
            item.interface(ObsoleteLayout)
        typed = assert_type(
            deps.topological(interface=ConsumerTiming, metadata_only=True),
            tuple[ConsumerTiming, ...],
        )
        assert typed[0].corner == "ss"
        assert not trace.commands
        timing = assert_type(deps.one(Consumer).libraries, ConsumerTiming)
        assert timing.published_version == "2.0"
        assert timing.data.read_text() == "shared"
        assert item.interface(Layout).abstract == timing.data
        assert trace.package_downloads == 1


@pytest.mark.conan_remote
def test_untyped_native_conan_input(catalog: Catalog, tmp_path: Path) -> None:
    library = tmp_path / "library"
    library.mkdir()
    (library / "conanfile.py").write_text("""from conan import ConanFile
from pathlib import Path
class Native(ConanFile):
    name = "tools"
    version = "1.0"
    def package(self):
        path = Path(self.package_folder) / "scripts" / "run.tcl"
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text("run")
""")
    native = catalog._client.export_package(library)
    catalog._client.upload(native.root.pref.repr_notime())
    recipe = tmp_path / "conanfile.py"
    recipe.write_text("""from vectra.api.recipes import Input,PackageRecipe
from vectra.api.runtime import Package
class Design(PackageRecipe):
    name = "design"
    version = "1.0"
    @classmethod
    def resolve_inputs(cls):
        yield Input("tools/1.0",Package,"build")
""")
    deps = catalog.prepare(locked_recipe(catalog, recipe)).context.build_inputs
    direct = catalog.get("tools/1.0")
    assert direct.files["scripts/run.tcl"].read_text() == "run"
    assert not deps.all(Timing)
    assert not deps["tools"].interfaces
    assert deps["tools"].file("scripts/run.tcl").read_text() == "run"
