"""Run a working recipe and publish its outputs against the same inputs."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from functools import cached_property, partial
from inspect import getattr_static
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from frozendict import deepfreeze, frozendict

from ... import timed
from ..._internal.conan.lockfile import validate_release_lockfile
from ..._internal.conan.types import declared_requirements
from ..._internal.publication.preparation import Publication, ReleaseInputs
from ..._internal.publication.release import publish, release_inputs
from ..errors import Conflict, InvalidPackage
from ..package import Result
from ..records import JSON, Record, Ref
from .context import Context

if TYPE_CHECKING:
    from ..._internal.publication import PackageInput
    from ..catalog import Catalog, Graph
    from ..recipes import PackageRecipe

C = TypeVar("C", bound=Context, covariant=True)


def _contents(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _check_lock(path: Path, expected: bytes | None) -> None:
    if _contents(path) != expected:
        raise Conflict(f"{path} changed during the run. Prepare the recipe again.")


def _working_graph(catalog: Catalog, recipe: PackageRecipe, lock: bytes | None, dev: bool) -> Graph:
    _check_lock(recipe.lockfile, lock)
    return recipe._resolve(catalog, dev=dev)


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise InvalidPackage(f"{label} must be a mapping with string keys")
    return value


def _context_settings(recipe: PackageRecipe, overrides: Mapping[str, object]) -> dict[str, Any]:
    defaults = _mapping(recipe.context_options(), f"{recipe.package_ref} context_options()")
    settings = {**defaults, **overrides}
    reserved = settings.keys() & {"ref", "dev", "_working", "_directory", "_resolve"}
    if reserved:
        raise InvalidPackage(
            f"{recipe.package_ref} cannot override context fields {sorted(reserved)}"
        )
    if "parameters" in settings:
        label = f"{recipe.package_ref} context parameters"
        settings["parameters"] = frozendict(
            {
                **_mapping(defaults.get("parameters", {}), label),
                **_mapping(overrides.get("parameters", {}), label),
            }
        )
    return settings


class Execution(Generic[C]):
    """Own the recipe, lock and transformation for a single prepared invocation."""

    def __init__(
        self,
        catalog: Catalog,
        recipe: PackageRecipe,
        context_type: type[C],
        *,
        dev: bool,
        **options: object,
    ) -> None:
        self._catalog = catalog
        self._recipe = recipe
        self._result = recipe._layout
        # Class methods bind a fresh method object on every lookup.
        self._transform_declaration = getattr_static(type(recipe), "transform")
        self._transform = type(recipe).transform
        self._origin = object()
        self._path = Path(recipe.recipe_folder) / "conanfile.py"
        self._lock = _contents(recipe.lockfile)
        self._context = context_type(
            ref=recipe.package_ref,
            dev=dev,
            _directory=self._path.parent,
            _working=recipe,
            _resolve=partial(_working_graph, catalog, recipe, self._lock, dev),
            **_context_settings(recipe, options),
        )
        self._validate_types()
        self._context.validate_inputs()

    def _validate_types(self) -> None:
        for item in self._recipe._inputs.values():
            if not item._active(root=True, dev=self.context.dev) and not item.pin:
                continue
            graph = self.context._graph
            selected = graph.resolve_ref(Ref(item.ref))
            info = graph.info(selected)
            try:
                item.result._check_input(info)
            except InvalidPackage as error:
                actual = (
                    ", ".join(f"{key} {data.version}" for key, data in info.interfaces.items())
                    or "Package"
                )
                raise InvalidPackage(
                    f"{self.context.ref} expects {item.result.__name__} for {item.scope} input "
                    f"{selected}, got {actual}. {error}"
                ) from error

    @property
    def context(self) -> C:
        """The same read-only inputs are passed to every tool and transformation."""
        return self._context

    def _check_recipe(self) -> None:
        _check_lock(self._recipe.lockfile, self._lock)
        if (
            self._recipe.result is not self._result.declaration
            or self._recipe.context_type is not type(self.context)
            or getattr_static(type(self._recipe), "transform") is not self._transform_declaration
        ):
            raise Conflict("The recipe changed during the run. Prepare the recipe again.")

    def run(self, directory: Path | None = None) -> Result:
        """Run once with these inputs and validate the prepared result."""
        self._check_recipe()
        if self._transform is None:
            raise InvalidPackage(f"{self.context.ref} has no transformation")
        if directory is None:
            root = self.context.recipe_dir / ".build"
            root.mkdir(parents=True, exist_ok=True)
            directory = Path(mkdtemp(prefix=f"{self.context.ref.package_name}-", dir=root))
        else:
            directory.mkdir(parents=True, exist_ok=True)
        with timed(
            f"Running {self.context.ref} in {directory}", logger=logging.getLogger(__name__)
        ):
            result = self._transform(self.context, directory)
        self._check_result(result)
        self._result._validate_outputs(
            str(self.context.ref), result.outputs, result.metadata, result.external_outputs
        )
        return replace(
            result,
            outputs=frozendict(result.outputs),
            metadata=deepfreeze(dict(result.metadata)),
            external_outputs=self._result._external_roles | result.external_outputs,
            _origin=self._origin,
        )

    def _check_result(self, result: Result) -> None:
        if not isinstance(result, Result):
            raise InvalidPackage(
                f"{self.context.ref} requires a Result, got {type(result).__name__}"
            )
        if result._origin is not None and result._origin is not self._origin:
            raise InvalidPackage(
                "Publish this result through the execution that ran the transformation"
            )
        reader = self._result
        if result._interfaces and set(result._interfaces) != set(reader._contracts.values()):
            actual = ", ".join(item.__name__ for item in result._interfaces)
            raise InvalidPackage(f"Expected {reader.name}, got {actual}")

    def run_and_publish(self) -> Record:
        """Run in a temporary directory, publish once, then clean up local outputs."""
        self._check_publishable()
        with TemporaryDirectory(prefix="vectra-run-") as temporary:
            directory = Path(temporary).resolve()
            result = self.run(directory)
            if any(
                result.outputs[key].resolve().is_relative_to(directory)
                for key in result.external_outputs
            ):
                raise InvalidPackage(
                    "External outputs must be stored outside the temporary directory"
                )
            return self.publish(result)

    def _check_publishable(self) -> ReleaseInputs:
        if self.context.dev:
            raise InvalidPackage("Cannot publish from a development context")
        self._check_recipe()
        self._recipe._check_export_hooks()
        validate_release_lockfile(self._recipe.lockfile)
        return self._release_inputs

    @cached_property
    def _release_inputs(self) -> ReleaseInputs:
        direct = tuple(map(Ref, declared_requirements(self._recipe)))
        if not direct and not type(self._recipe).options:
            return ReleaseInputs()
        return release_inputs(self.context._graph, direct)

    def publish(self, result: Result | None = None) -> Record:
        """Publish prepared files against the original inputs without running any tool."""
        inputs = self._check_publishable()
        publication = Publication.prepare(
            self._path,
            self._prepare_publication(result),
            inputs,
            attributes=self._recipe._export_attributes(),
        )
        _check_lock(self._recipe.lockfile, self._lock)
        return publish(self._catalog, publication, lockfile=self._recipe.lockfile)

    def _prepare_publication(self, result: Result | None) -> PackageInput:
        if result is None and self._transform is not None:
            raise InvalidPackage(
                f"{self.context.ref} requires a prepared result. Use execution.publish(result)"
            )
        if result is not None:
            self._check_result(result)
        record = self._recipe._publication_input(result)
        if self._result._contracts:
            self._validate_publication(record)
        if self._result._required_roles:
            record.map_artifacts(generated=result is not None)
        self._recipe.prepare_publication_files(record.files, record.external_names)
        return record

    def _validate_publication(self, record: PackageInput) -> None:
        """Validate the actual role mappings and metadata returned by recipe hooks."""
        outputs = {}
        external = set()
        metadata: dict[str, JSON] = {}
        for name, contract in self._result._contracts.items():
            data = record.interfaces[contract.id]
            contract._validate_metadata(data.payload, str(record.ref))
            metadata[name] = data.payload
            for role, filename in data.artifacts.items():
                key = self._result._role_keys[name][role]
                outputs[key] = record.files[filename]
                if filename in record.external_names:
                    external.add(key)
        self._result._validate_outputs(
            str(record.ref), outputs, metadata.get("", metadata), frozenset(external)
        )
