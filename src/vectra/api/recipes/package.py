"""Common Conan hooks for component packages and downstream stages."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar

from conan import ConanFile  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.tools.files import update_conandata  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from ..._internal import PACKAGED_SOURCES_MANIFEST
from ..._internal.errors import InvalidPackage
from ..._internal.log_sections import error_detail
from ..._internal.packages.records import JSON, Ref, package_types
from ..._internal.publication.inputs import PackageInput, publication_for, require_publication


class PackageRecipe(ConanFile):  # type: ignore[misc]
    """Declare one Vectra package in a checked-in ``conanfile.py``.

    Declare pkg_types to group installed inputs. Include "rtl" for RTL projects.
    Each recipe owns its version. Use Conan requires to declare dependencies.
    Set outputs to a mapping of artifact names or the path to a YAML manifest.
    """

    outputs: ClassVar[str | Mapping[str, str | Mapping[str, str | bool]] | None] = None
    payload: ClassVar[JSON] = None
    pkg_types: ClassVar[tuple[str, ...] | list[str]] = ()

    name: str | None
    version: str | None
    conan_data: dict[str, object] | None

    @property
    def _package_types(self) -> tuple[str, ...]:
        return package_types(self.pkg_types)

    @property
    def track_sources(self) -> bool:
        """Track Git by default for RTL. Recipes can override this with a boolean."""
        return "rtl" in self.pkg_types

    def source_variables_hook(self, _root: Path) -> Mapping[str, str]:
        """Provide path variable overrides for this component's source manifest.

        Called when the flow resolves RTL inputs. The root is the directory
        containing the manifest in the checkout or Conan package. The returned
        values take precedence over the process environment for this component.
        """
        return {}

    def build_input(self, ref: str) -> None:
        """Declare a private host dependency in requirements()."""
        self.requires(ref, visible=False)

    @property
    def _package_ref(self) -> Ref:
        """The package coordinates declared by the working recipe."""
        if not self.name or not self.version:
            raise InvalidPackage("Set a package name and version")
        return Ref(f"{self.name}/{self.version}")

    def _publication_input(self, *, editable: bool = False) -> PackageInput:
        if hasattr(self, "output_schema") or hasattr(self, "artifacts"):
            raise InvalidPackage(
                f"{self._package_ref}: replace output_schema or artifacts with outputs"
            )
        root = Path(self.recipe_folder)
        record = PackageInput(
            self._package_ref,
            self.payload,
            source=root if self.track_sources else None,
            pkg_types=self._package_types,
        )
        if self.outputs is not None:
            from ..._internal.publication.outputs import collect_outputs

            collect_outputs(record, root, self.outputs, editable=editable)
        if "rtl" in record.pkg_types and not self.track_sources:
            _include_rtl_manifest(record, root)
        return record

    @property
    def lockfile(self) -> Path:
        """The checked-in Conan lockfile alongside the recipe."""
        return Path(self.recipe_folder) / "conan.lock"

    def init(self) -> None:
        """Supply the resolved requirements during export without reading local outputs."""
        publication = publication_for(Path(self.recipe_folder))
        if publication is None:
            return
        if self.name is None:
            self.name = publication.record.ref.package_name
        if self.version is None:
            self.version = publication.record.ref.version
        self.conan_data = {**(self.conan_data or {}), "requires": list(publication.requirements)}

    def layout(self) -> None:
        """Expose project sources through Conan's editable layout."""
        self.folders.source = "."
        self.cpp.source.srcdirs = ["."]

    def export(self) -> None:
        """Write publication metadata directly into Conan's recipe export."""
        publication = require_publication(Path(self.recipe_folder))
        data: dict[str, JSON] = {
            "requires": list(publication.requirements),
            "vectra": publication.metadata,
        }
        if type(self).options:
            data["configurable"] = True
        if (source := publication.record.source) is not None:
            git = Git(self, str(source))
            url, commit = git.get_url_and_commit(repository=True)
            root = Path(git.get_repo_root()).resolve()
            recipe = publication.recipe_file.parent
            directory = recipe if recipe.is_relative_to(root) else source
            data["scm"] = {
                "url": url,
                "commit": commit,
                "recipe_dir": directory.relative_to(root).as_posix(),
            }
        update_conandata(self, data)

    def source(self) -> None:
        """Retrieve the published Git checkout when Conan requests sources."""
        if not (self.conan_data or {}).get("scm"):
            return
        try:
            Git(self, "source").checkout_from_conandata_coordinates()
        except Exception as error:
            # Conan can drop the recipe name for hooks inherited outside conanfile.py.
            detail = error_detail(error)
            if not isinstance(error, ConanException):
                detail = f"{type(error).__name__}: {detail}"
            raise ConanException(
                f"Git checkout failed for {self.ref.repr_notime()}: {detail}"
            ) from error

    def package(self) -> None:
        """Copy the selected output files from their original locations."""
        publication = require_publication(Path(self.recipe_folder))
        publication.copy_files(Path(self.package_folder) / "artifacts")


def _include_rtl_manifest(record: PackageInput, root: Path) -> None:
    name = PACKAGED_SOURCES_MANIFEST
    path = root / name
    if name in record.external_names:
        raise InvalidPackage(f"{name} must be included in the Conan package")
    if name in record.files and record.files[name].resolve() != path.resolve():
        raise InvalidPackage(f"Publication must use the declared {name}")
    if path.is_file():
        record.files[name] = path
