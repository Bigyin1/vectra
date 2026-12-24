"""Fixed recipe for record-based fixtures."""

from conan.tools.files import update_conandata  # type: ignore[import-untyped]

from vectra._internal.packages.records import Ref
from vectra.api.recipes import PackageRecipe


class FixtureRecipe(PackageRecipe):
    pkg_types = ("fixture",)

    def init(self) -> None:
        reference = (self.conan_data or {}).get("ref")
        if isinstance(reference, str):
            ref = Ref(reference)
            self.name = ref.package_name
            self.version = ref.version
        else:
            super().init()

    def requirements(self) -> None:
        refs = (self.conan_data or {}).get("requires")
        if isinstance(refs, list):
            for ref in refs:
                self.requires(ref)

    def export(self) -> None:
        super().export()
        update_conandata(self, {"ref": f"{self.name}/{self.version}"})
