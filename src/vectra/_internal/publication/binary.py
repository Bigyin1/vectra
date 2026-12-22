"""Prebuilt artifacts. Conan can resolve and install this recipe without its producer."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from conan import ConanFile  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.tools.files import update_conandata  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]


def runtime_refs(data: Mapping[str, object]) -> tuple[str, ...]:
    """Decode the exported list without importing Vectra in Conan consumers."""
    refs = data.get("requires", ())
    if not isinstance(refs, (list, tuple)) or not all(isinstance(ref, str) for ref in refs):
        raise ConanException("Expected a sequence of package references in requires")
    return tuple(refs)


def pinned_runtime_names(data: Mapping[str, object] | None) -> set[str]:
    """Only direct runtime requirements can affect the exported binary ID."""
    if not data or "vectra" not in data:
        return set()
    pins = data.get("pins", ())
    if not isinstance(pins, (list, tuple)):
        raise ConanException("Expected a list of Vectra pins")
    runtime = set(runtime_refs(data))
    names = set()
    for pin in pins:
        if not isinstance(pin, Mapping) or not isinstance(pin.get("ref"), str):
            raise ConanException("Expected a package reference in Vectra pins")
        if pin["ref"] in runtime:
            names.add(pin["ref"].partition("/")[0])
    return names


class BinaryRecipe(ConanFile):  # type: ignore[misc]
    # Package declarations
    requires: Any
    name: str | None
    version: str | None
    conan_data: dict[str, object] | None

    def init(self) -> None:
        # Only the publisher needs Vectra. The stored recipe has conandata.yml.
        if self.conan_data is not None and "requires" in self.conan_data:
            return
        from vectra._internal.publication.preparation import require_publication

        publication = require_publication(Path(self.recipe_folder))
        self.name = publication.ref.package_name
        self.version = publication.ref.version
        self.conan_data = publication.conan_data()

    def requirements(self) -> None:
        runtime = runtime_refs(self.conan_data or {})
        direct = self.conf.get("user.vectra:direct_install", default=False, check_type=bool)
        for ref in runtime:
            if direct:
                self._require_pin(ref)
            else:
                self.requires(ref)

    def _require_pin(self, ref: str) -> None:
        """Keep a host constraint visible without demanding its files downstream."""
        self.requires(
            ref, visible=True, headers=False, libs=False, run=False, package_id_mode="full_mode"
        )

    def export(self) -> None:
        """Write publication metadata directly into Conan's recipe export."""
        from vectra._internal.publication.preparation import require_publication

        publication = require_publication(Path(self.recipe_folder))
        data = publication.conan_data()
        if (source := publication.source) is not None:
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
            detail = f"{type(error).__name__}: {error}"
            raise ConanException(
                f"Git checkout failed for {self.ref.repr_notime()}: {detail}"
            ) from error

    def package_id(self) -> None:
        """Keep the package's own options and the selected runtime binary identities."""
        names = pinned_runtime_names(self.conan_data)
        requirements = self.info.requires
        requirements.remove(*(name for name in requirements.pkg_names if name not in names))
        requirements.full_mode()

    def package(self) -> None:
        """Copy the selected output files from their original locations."""
        from vectra._internal.publication.preparation import require_publication

        publication = require_publication(Path(self.recipe_folder))
        publication.copy_files(Path(self.package_folder) / "artifacts")
