"""Fixed recipe for record-based fixtures."""

from vectra.api.recipes import PackageRecipe
from vectra.api.records import Ref


class FixtureRecipe(PackageRecipe):
    def init(self) -> None:
        reference = (self.conan_data or {}).get("ref")
        if isinstance(reference, str):
            ref = Ref(reference)
            self.name = ref.package_name
            self.version = ref.version
        else:
            super().init()
