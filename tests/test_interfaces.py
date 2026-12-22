"""Structural contracts and consumer-selected interface compatibility."""

from pathlib import Path
from typing import ClassVar

import pytest
from typing_extensions import assert_type

from tests.helpers import locked_recipe
from tests.operation_trace import trace_operations
from vectra._internal.packages.recipe import StoredRecipe
from vectra.api.catalog import Catalog
from vectra.api.errors import CatalogError, InvalidPackage
from vectra.api.recipes import Input, PackageRecipe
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


class Chip(Package):
    requires_interfaces: ClassVar[tuple[type[Interface], ...]] = (
        Timing,
        Layout,
    )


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
    requires_interfaces: ClassVar[tuple[type[Interface], ...]] = (ConsumerTiming,)


class FullConsumer(Consumer):
    requires_interfaces: ClassVar[tuple[type[Interface], ...]] = (Layout,)


class Unsupported(Consumer):
    requires_interfaces: ClassVar[tuple[type[Interface], ...]] = (ObsoleteLayout,)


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


def test_contract_declarations(tmp_path: Path) -> None:
    with pytest.raises(InvalidPackage, match="Duplicate interface"):
        type("Invalid", (Package,), {"requires_interfaces": (Timing, ConsumerTiming)})
    with pytest.raises(InvalidPackage, match="Interface subclass"):
        type("Invalid", (Package,), {"requires_interfaces": (Chip,)})
    with pytest.raises(InvalidPackage, match="requirements on a Package"):
        type("Invalid", (Interface,), {"requires_interfaces": (Timing,)})
    timing = Timing.create(liberty=tmp_path / "a", corner="ss")
    result = Result.combine(timing, Layout.create(abstract=tmp_path / "b", corner=3))
    assert result.outputs == {
        "test.timing.shared": tmp_path / "a",
        "test.layout.shared": tmp_path / "b",
    }
    with pytest.raises(InvalidPackage, match="Duplicate interface"):
        Result.combine(timing, timing)
    with pytest.raises(InvalidPackage, match="individual"):
        Result.combine(timing, Result({}))
    with pytest.raises(InvalidPackage, match="Declare fields"):
        type("InvalidField", (Package,), {"item": Artifact()})
    with pytest.raises(InvalidPackage, match="Reserved"):
        type("InvalidName", (Interface,), {"file": Artifact()})
    with pytest.raises(InvalidPackage, match="Declare id"):
        type("Old", (Package,), {"schema_id": "obsolete"})
    with pytest.raises(InvalidPackage, match="non-empty input group"):
        Input("cells/1.0", Timing, "runtime", group=" ")
    with pytest.raises(InvalidPackage, match="inherit_pins"):
        Input("cells/1.0", Timing, "runtime", inherit_pins=True)


class ExternalLayout(Interface):
    id = "test.external"
    version = "1.0"
    abstract = Artifact("shared", external=True)


class MixedStorage(Package):
    requires_interfaces: ClassVar[tuple[type[Interface], ...]] = (
        ExternalLayout,
        Timing,
    )


@pytest.mark.conan_remote
@pytest.mark.parametrize("reader", [Chip, MixedStorage])
def test_interface_local_artifacts(catalog: Catalog, tmp_path: Path, reader: type[Package]) -> None:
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
        result = Result.combine(
            Timing.create(liberty=timing, corner="ss"), Layout.create(abstract=layout, corner=2)
        )
    else:
        result = Result.combine(
            Timing.create(liberty=timing, corner="ss"), ExternalLayout.create(abstract=layout)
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
    recipe.write_text("""from tests.test_interfaces import Layout, Timing
from vectra.api.recipes import PackageRecipe

class Recipe(PackageRecipe):
    name = "cells"
    version = "1.0"
    result = (Timing, Layout)
    artifacts = {"cells.dat": "cells.dat"}
    artifact_roles = {"test.layout.shared": "cells.dat", "test.timing.shared": "cells.dat"}
    payload = {"test.timing": {"corner": "ss", "extra": 1}, "test.layout": {"corner": 3}}
""")
    artifact = tmp_path / "cells.dat"
    artifact.write_text("shared")
    execution = catalog.prepare(locked_recipe(catalog, recipe))
    with pytest.raises(InvalidPackage, match=r"Unknown interfaces on Timing, Layout.*timming"):
        execution.publish(Result({"shared": artifact}, {"timming": {"corner": "ss"}}))
    published = execution.publish()
    assert published.interfaces[Timing.id].metadata["extra"] == 1

    recipe.write_text(recipe.read_text().replace('"test.timing"', '"timming"'))
    with pytest.raises(CatalogError, match=r"Unknown interfaces on Timing, Layout.*timming"):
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
    assert package.interface(Consumer).interface(ConsumerTiming).corner == "ss"
    with pytest.raises(InvalidPackage, match=r"Missing interface test\.layout"):
        FullConsumer.check_interface(record)


def _publish_chip(conan_server: LocalServer, tmp_path: Path) -> None:
    producer = Catalog(conan_server.configure(tmp_path / "producer"))
    path = tmp_path / "conanfile.py"
    path.write_text("""from tests.test_interfaces import Layout, Timing
from vectra.api.recipes import PackageRecipe

class Recipe(PackageRecipe):
    name = "cells"
    version = "1.0"
    result = (Timing, Layout)
""")
    artifact = tmp_path / "cells.dat"
    artifact.write_text("shared")
    result = Result.combine(
        Timing.create(liberty=artifact, corner="ss"), Layout.create(abstract=artifact, corner=3)
    )
    execution = producer.prepare(locked_recipe(producer, path))
    with pytest.raises(InvalidPackage, match="Expected Timing, Layout"):
        execution.publish(Timing.create(liberty=artifact, corner="ss"))
    release = execution.publish(result)
    assert release.file_names == ("cells.dat",)
    assert set(release.interfaces) == {"test.timing", "test.layout"}
    schema = release.interfaces[Timing.id].metadata_schema
    required = schema["required"]
    assert isinstance(required, tuple) and "corner" in required
    assert Chip(release).interface(Layout).corner == 3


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
        assert full.interface(ConsumerTiming).corner == "ss"
        assert full.interface(Layout).corner == 3
        assert not hasattr(full, "published_version")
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
        assert direct[0].interface(Layout).published_version == "1.0"
        assert (
            assert_type(deps.all(FullConsumer), tuple[FullConsumer, ...])[0]
            .interface(Layout)
            .corner
            == 3
        )
        assert (
            assert_type(deps.one(FullConsumer), FullConsumer).interface(ConsumerTiming).corner
            == "ss"
        )
        ordered = assert_type(
            deps.topological(interface=FullConsumer, metadata_only=True),
            tuple[FullConsumer, ...],
        )
        assert ordered[0].interface(ConsumerTiming).corner == "ss"
        assert not trace.commands
        timing = assert_type(deps.one(Consumer).interface(ConsumerTiming), ConsumerTiming)
        assert timing.published_version == "2.0"
        assert timing.data.read_text() == "shared"
        assert item.interface(Layout).abstract == timing.data
        assert full.interface(Layout).abstract == full.interface(ConsumerTiming).data == timing.data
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


def test_tuple_result_checks_interfaces_before_publication() -> None:
    with pytest.raises(InvalidPackage, match="Duplicate interface"):
        type("Duplicate", (PackageRecipe,), {"result": (Timing, ConsumerTiming)})
    with pytest.raises(InvalidPackage, match="single interface"):
        type("Missing", (PackageRecipe,), {"result": ()})
    with pytest.raises(InvalidPackage, match="Interface subclass"):
        type("Nested", (PackageRecipe,), {"result": (Layout, Chip)})


class TaggedTiming(Consumer):
    requires_tags = ("test.timing",)


class TaggedMemory(TaggedTiming):
    requires_tags = ("memory",)


@pytest.mark.conan_remote
def test_tags_filter_every_query_and_validate_typed_inputs(
    catalog: Catalog, tmp_path: Path
) -> None:
    for kind in ("memory", "library"):
        folder = tmp_path / kind
        folder.mkdir()
        path = folder / "conanfile.py"
        path.write_text(f"""from tests.test_interfaces import Timing
from vectra.api.recipes import PackageRecipe
class Release(PackageRecipe):
    name = "{kind}"
    version = "1.0"
    result = Timing
    tags = ("test.timing", "{kind}", "{kind}")
    artifacts = {{"shared": "report.txt"}}
    payload = {{"corner": "ss"}}
""")
        (folder / "report.txt").write_text(kind)
        execution = catalog.prepare(locked_recipe(catalog, path))
        assert execution.context.package.tags == {kind, "test.timing"}
        published = execution.publish()
        assert published.to_dict()["tags"] == (kind, "test.timing")
    path = tmp_path / "conanfile.py"
    path.write_text("""from vectra.api.recipes import PackageRecipe
class Consumer(PackageRecipe):
    name = "consumer"
    version = "1.0"
    requires = ("memory/1.0", "library/1.0")
""")
    ctx = catalog.prepare(locked_recipe(catalog, path)).context
    with trace_operations() as trace:
        deps = ctx.dependencies
        assert len(deps.all(TaggedTiming)) == 2
        memory = deps.one(TaggedMemory)
        assert memory.tags == {"test.timing", "memory"}
        assert deps["library"].has_interface(TaggedMemory)
        with pytest.raises(InvalidPackage, match=r"Missing package tags.*memory"):
            deps["library"].interface(TaggedMemory)
        assert (
            deps.all(TaggedMemory)
            == deps.direct(interface=TaggedMemory)
            == deps.topological(interface=TaggedMemory)
            == (memory,)
        )
        assert not trace.installs
        with pytest.raises(InvalidPackage, match="part of the selection"):
            ctx.materialize((memory,), sources=(deps["library"],))
    path.write_text("""from tests.test_interfaces import TaggedMemory
from vectra.api.recipes import Input, PackageRecipe
class Consumer(PackageRecipe):
    name = "consumer"
    version = "1.0"
    @classmethod
    def resolve_inputs(cls):
        yield Input("library/1.0", TaggedMemory, "runtime")
""")
    with pytest.raises(InvalidPackage, match=r"Missing package tags.*memory"):
        catalog.prepare(locked_recipe(catalog, path))


def test_invalid_tag_and_legacy_reader_declarations() -> None:
    for tags in ("memory", ("",), (" spaced ",)):
        with pytest.raises(InvalidPackage, match="package tags"):
            type("Invalid", (PackageRecipe,), {"tags": tags})
    with pytest.raises(InvalidPackage, match="must declare package tags"):
        type("MissingTag", (PackageRecipe,), {"result": TaggedMemory})
    with pytest.raises(InvalidPackage, match="requires_interfaces"):
        type("Legacy", (Package,), {"requires": (Timing,)})
