"""Prebuilt artifacts. Conan can resolve and install this recipe without its producer."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from conan import ConanFile  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.tools.files import update_conandata  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]


def requirement_refs(data: Mapping[str, object], key: str = "requires") -> tuple[str, ...]:
    """Decode the exported list without importing Vectra in Conan consumers."""
    refs = data.get(key, ())
    if not isinstance(refs, (list, tuple)) or not all(isinstance(ref, str) for ref in refs):
        raise ConanException(f"Expected a sequence of package references in {key}")
    return tuple(refs)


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
        data = self.conan_data or {}
        build = set(requirement_refs(data, "build"))
        options = data.get("input_options", {})
        if not isinstance(options, Mapping):
            raise ConanException("Expected a mapping of input options")
        mode = data.get("package_id_mode")
        if mode is not None and not isinstance(mode, str):
            raise ConanException("Expected a Conan package ID mode")
        for ref in requirement_refs(data):
            if mode is None:
                self.requires(ref)
            else:
                self._require(ref, build=ref in build, options=options.get(ref), mode=mode)

    def _require(
        self, ref: str, *, build: bool, options: Mapping[str, object] | None, mode: str
    ) -> None:
        # The producer sees the whole input, consumers only need its version in the graph.
        traits = (
            {"transitive_headers": False, "transitive_libs": False, "run": False} if build else {}
        )
        self.requires(ref, options=options, package_id_mode=mode, **traits)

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

    def package(self) -> None:
        """Copy the selected output files from their original locations."""
        from vectra._internal.publication.preparation import require_publication

        publication = require_publication(Path(self.recipe_folder))
        publication.copy_files(Path(self.package_folder) / "artifacts")
