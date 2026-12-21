"""Native Conan lifecycle shared by authored recipes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from conan import ConanFile  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from conan.tools.files import update_conandata  # type: ignore[import-untyped]
from conan.tools.scm import Git  # type: ignore[import-untyped]

from ...api.records import JSON
from ..conan.types import requirement_list
from ..log_sections import error_detail
from .preparation import publication_for, require_publication


class ConanHooks(ConanFile):  # type: ignore[misc]
    """Expose the working declaration or the immutable snapshot to Conan."""

    requires: Any
    name: str | None
    version: str | None
    conan_data: dict[str, object] | None

    def init(self) -> None:
        """Expose metadata and local paths for an editable Conan project."""
        data = self.conan_data or {}
        publication = publication_for(Path(self.recipe_folder))
        if publication is not None:
            if self.name is None:
                self.name = publication.ref.package_name
            if self.version is None:
                self.version = publication.ref.version
            self.conan_data = {**data, "requires": list(publication.requirements)}
            return
        if "requires" in data:
            return
        record = self._publication_input()
        self.conan_data = {
            **data,
            "vectra": record._metadata(),
            "upstream": self._upstream_names,
            "files": {name: str(path) for name, path in record.files.items()},
        }

    def requirements(self) -> None:
        """Replay the pinned inputs of exports, or extend a working consumer for tools."""
        data = self.conan_data or {}
        if "requires" in data:
            # Conan constructs self.requires from the class before init(). Exported
            # recipes replace that declaration with the same edges at exact revisions.
            self.requires = type(self.requires)(data["requires"])
            return
        dev = self.conf.get("user.vectra:dev", default=False, check_type=bool)
        if self._inputs:
            self._apply_inputs(dev=dev)
            return
        for reference in requirement_list(self.upstream):
            self.requires(reference)
        if dev:
            for reference in self.dev_requires:
                self.requires(reference)

    def _apply_inputs(self, *, dev: bool) -> None:
        active = {"runtime"}
        # Conan also marks the target of --requires as a consumer. Only
        # graph roots loaded from a working conanfile run the build here.
        if self._conan_node.recipe == "Consumer":
            active.add("build")
            if dev:
                active.add("dev")
        for item in self._inputs:
            if item.scope in active:
                self.requires(item.ref)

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
        if publication.built_with:
            data["built_with"] = list(publication.built_with)
        if self._upstream_names:
            data["upstream"] = list(self._upstream_names)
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
            # Conan can drop the recipe name for hooks inherited outside conanfile.py.
            detail = error_detail(error)
            if not isinstance(error, ConanException):
                detail = f"{type(error).__name__}: {detail}"
            raise ConanException(
                f"Git checkout failed for {self.ref.repr_notime()}: {detail}"
            ) from error

    def package_id(self) -> None:
        """Let the package's own Conan options select its binary."""
        self.info.requires.clear()

    def package(self) -> None:
        """Copy the selected output files from their original locations."""
        publication = require_publication(Path(self.recipe_folder))
        publication.copy_files(Path(self.package_folder) / "artifacts")
