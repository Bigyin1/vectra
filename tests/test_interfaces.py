"""Structural contracts and consumer-selected interface compatibility."""

from pathlib import Path

import pytest
from typing_extensions import assert_type

from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from vectra._internal.packages.recipe import StoredRecipe
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, InvalidPackage
from vectra.api.recipes import Input
from vectra.api.runtime import Artifact, GitSources, Interface, Metadata, Package, Result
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


class Chip(Interface):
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


class Consumer(Interface):
    libraries = ConsumerTiming.bind()


class FullConsumer(Consumer):
    physical = Layout.bind()


class Unsupported(Consumer):
    physical = ObsoleteLayout.bind()


@pytest.mark.parametrize(
    "extra",
    [
        {"id": "test.composite"},
        {"version": "2.0"},
        {"optional_roles": ("extra",)},
        {"extra": Artifact()},
        {"info": Metadata(str)},
        {"sources": GitSources(optional=True)},
    ],
)
def test_inherited_composition_rejects_leaf_declarations(extra: dict[str, object]) -> None:
    with pytest.raises(InvalidPackage, match="Composite"):
        type("Mixed", (Consumer,), extra)


def test_generic_package_has_no_declaration_api() -> None:
    assert not hasattr(Package, "create")
    with pytest.raises(InvalidPackage, match="Declare fields"):
        type("InvalidBinding", (Package,), {"item": Timing.bind()})


def test_contract_declarations(tmp_path: Path) -> None:
    with pytest.raises(InvalidPackage, match="Duplicate interface"):

        class Invalid(Interface):
            first = Timing.bind()
            second = ConsumerTiming.bind()

    with pytest.raises(InvalidPackage, match="nested interfaces"):

        class Nested(Interface):
            nested = Chip.bind()

    result = Chip.create(
        timing={"liberty": tmp_path / "a", "corner": "ss"},
        layout={"abstract": tmp_path / "b", "corner": 3},
    )
    assert result.outputs == {"timing.shared": tmp_path / "a", "layout.shared": tmp_path / "b"}
    with pytest.raises(InvalidPackage, match="shadow inherited"):
        type("Shadow", (Chip,), {"timing": None})
    with pytest.raises(InvalidPackage, match="Unknown bindings"):
        Chip.create(extra={})
    with pytest.raises(InvalidPackage, match="Expected fields"):
        Chip.create(timing=tmp_path)
    with pytest.raises(InvalidPackage, match="Declare fields"):
        type("InvalidField", (Package,), {"item": Artifact()})
    with pytest.raises(InvalidPackage, match="Reserved"):
        type("InvalidName", (Interface,), {"file": Layout.bind()})
    with pytest.raises(InvalidPackage, match="Declare id"):
        type("Old", (Package,), {"schema_id": "obsolete"})
    with pytest.raises(InvalidPackage, match="inherit_pins"):
        Input("cells/1.0", Timing, "runtime", inherit_pins=True)


class ExternalLayout(Interface):
    id = "test.external"
    version = "1.0"
    abstract = Artifact("shared", external=True)


class MixedStorage(Interface):
    layout = ExternalLayout.bind()
    timing = Timing.bind()


@pytest.mark.conan_remote
@pytest.mark.parametrize("reader", [Chip, MixedStorage])
def test_interface_local_artifacts(
    catalog: Catalog, tmp_path: Path, reader: type[Interface]
) -> None:
    recipe = tmp_path / "conanfile.py"
    recipe.write_text(f"""from tests.test_interfaces import {reader.__name__}
from vectra.api.recipes import PackageRecipe

class Recipe(PackageRecipe):
    name = "reports"
    version = "1.0"
    result = {reader.__name__}
""")
    timing = tmp_path / "report.txt"
    layout = tmp_path / "physical" / "report.txt"
    timing.write_text("timing")
    if reader is Chip:
        layout.parent.mkdir()
        layout.write_text("layout")
        result = Chip.create(
            timing={"liberty": timing, "corner": "ss"}, layout={"abstract": layout, "corner": 2}
        )
    else:
        result = MixedStorage.create(
            timing={"liberty": timing, "corner": "ss"}, layout={"abstract": layout}
        )
    release = catalog.prepare(locked_recipe(catalog, recipe)).publish(result)
    package = Package(catalog.get(release.ref))
    assert package.interface(ConsumerTiming).data.read_text() == "timing"
    if reader is Chip:
        assert package.interface(Layout).abstract.read_text() == "layout"
    else:
        assert package.interface(ExternalLayout).abstract == layout
    with pytest.raises(InvalidPackage, match="Ambiguous artifact role"):
        package.file("shared")


@pytest.mark.conan_remote
def test_public_recipe_hooks(catalog: Catalog, tmp_path: Path) -> None:
    recipe = tmp_path / "conanfile.py"
    recipe.write_text("""from tests.test_interfaces import Timing
from vectra.api.recipes import PackageRecipe

class Recipe(PackageRecipe):
    name = "timing"
    version = "1.0"
    result = Timing
    payload = {"corner": "ss"}

    @classmethod
    def validate_result_type(cls):
        if cls.result.interface_type(Timing.id) is None:
            raise ValueError("Missing timing")

    def artifact_paths(self):
        return {"shared": "report.txt"}

    def interface_metadata(self, interface_id, metadata):
        return {**metadata, "format": interface_id}

    def prepare_publication_files(self, files, external_names):
        files["extra.txt"] = files["shared"]
""")
    (tmp_path / "report.txt").write_text("timing")
    published = catalog.prepare(locked_recipe(catalog, recipe)).publish()
    assert published.interfaces[Timing.id].metadata == {"format": Timing.id, "corner": "ss"}
    assert published.files["extra.txt"].read_text() == "timing"

    recipe.write_text(recipe.read_text().replace('**metadata, "format"', '"format"'))
    with pytest.raises(InvalidPackage, match="missing metadata 'corner'"):
        catalog.prepare(locked_recipe(catalog, recipe)).publish()


@pytest.mark.conan_remote
def test_unknown_metadata_binding_cannot_disappear(catalog: Catalog, tmp_path: Path) -> None:
    recipe = tmp_path / "conanfile.py"
    recipe.write_text("""from tests.test_interfaces import Chip
from vectra.api.recipes import PackageRecipe

class Recipe(PackageRecipe):
    name = "cells"
    version = "1.0"
    result = Chip
    artifacts = {"cells.dat": "cells.dat"}
    artifact_roles = {"layout.shared": "cells.dat", "timing.shared": "cells.dat"}
    payload = {"timing": {"corner": "ss", "extra": 1}, "layout": {"corner": 3}}
""")
    artifact = tmp_path / "cells.dat"
    artifact.write_text("shared")
    execution = catalog.prepare(locked_recipe(catalog, recipe))
    with pytest.raises(InvalidPackage, match=r"Unknown bindings on Chip.*timming"):
        execution.publish(Result({"shared": artifact}, {"timming": {"corner": "ss"}}))
    published = execution.publish()
    assert published.interfaces[Timing.id].metadata["extra"] == 1

    recipe.write_text(recipe.read_text().replace('"timing"', '"timming"'))
    with pytest.raises(CatalogError, match=r"Unknown bindings on Chip.*timming"):
        catalog.read_recipe(recipe)


def test_composition_reads_published_interfaces_without_producer_classes(tmp_path: Path) -> None:
    (tmp_path / "conandata.yml").write_text("""\
requires: []
vectra:
  payload: null
  files: [cells.dat]
  interfaces:
    test.timing:
      version: "2.0"
      artifacts: {shared: cells.dat}
      metadata: {corner: ss}
""")
    record = StoredRecipe(tmp_path, reference="cells/1.0#rev").record
    package = Package(record)
    assert package.has_interface(Consumer)
    assert not package.has_interface(FullConsumer)
    assert package.interface(Consumer).libraries.corner == "ss"
    with pytest.raises(InvalidPackage, match=r"Missing interface test\.layout"):
        FullConsumer.check_interface(record)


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
    recipe = tmp_path / "consumer" / "conanfile.py"
    recipe.parent.mkdir()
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
        assert item.has_interface(Unsupported)
        with pytest.raises(InvalidPackage, match=r"test\.layout"):
            item.interface(Unsupported)
        full = assert_type(item.interface(FullConsumer), FullConsumer)
        assert full.libraries.corner == "ss"
        assert full.physical.corner == 3
        with pytest.raises(InvalidPackage, match="bound interface"):
            _ = full.published_version
        with pytest.raises(InvalidPackage, match=r"test\.layout"):
            deps.all(Unsupported)
        with pytest.raises(InvalidPackage, match=r"test\.layout"):
            item.interface(ObsoleteLayout)
        typed = assert_type(
            deps.topological(interface=ConsumerTiming, metadata_only=True),
            tuple[ConsumerTiming, ...],
        )
        assert typed[0].corner == "ss"
        direct = assert_type(
            deps.direct(interface=FullConsumer, metadata_only=True), tuple[FullConsumer, ...]
        )
        assert direct[0].physical.published_version == "1.0"
        assert assert_type(deps.all(FullConsumer), tuple[FullConsumer, ...])[0].physical.corner == 3
        assert assert_type(deps.one(FullConsumer), FullConsumer).libraries.corner == "ss"
        ordered = assert_type(
            deps.topological(interface=FullConsumer, metadata_only=True),
            tuple[FullConsumer, ...],
        )
        assert ordered[0].libraries.corner == "ss"
        assert not trace.commands
        timing = assert_type(deps.one(Consumer).libraries, ConsumerTiming)
        assert timing.published_version == "2.0"
        assert timing.data.read_text() == "shared"
        assert item.interface(Layout).abstract == timing.data
        assert full.physical.abstract == full.libraries.data == timing.data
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
    assert not deps["tools"].has_interface(FullConsumer)
    with pytest.raises(InvalidPackage, match=r"Missing interface test\.timing"):
        deps["tools"].interface(FullConsumer)
    assert deps["tools"].file("scripts/run.tcl").read_text() == "run"
