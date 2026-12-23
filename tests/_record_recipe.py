"""Fixed recipe for record-based fixtures."""

from conan.tools.files import update_conandata  # type: ignore[import-untyped]

from vectra._internal.publication.binary import BinaryRecipe
from vectra.api.records import Ref


class FixtureRecipe(BinaryRecipe):
    def init(self) -> None:
        reference = (self.conan_data or {}).get("ref")
        if isinstance(reference, str):
            ref = Ref(reference)
            self.name = ref.package_name
            self.version = ref.version
        else:
            super().init()

    def export(self) -> None:
        super().export()
        update_conandata(self, {"ref": f"{self.name}/{self.version}"})
