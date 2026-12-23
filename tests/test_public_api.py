"""Check the recipe API and keep internal data models independent of Conan."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from textwrap import dedent

from tests.fixture_publication import create_lockfile
from vectra._internal.packages.catalog import Catalog


def test_recipe_api_and_lightweight_internal_models(catalog: Catalog, tmp_path: Path) -> None:
    recipe = tmp_path / "conanfile.py"
    recipe.write_text(
        "from vectra.api import PackageRecipe\nclass Project(PackageRecipe):\n"
        '    name = "public.rtl.rtl"\n    version = "v1"\n'
    )
    create_lockfile(catalog, tmp_path)
    code = dedent("""
        import sys
        from importlib.util import find_spec
        from pathlib import Path

        sys.path.insert(0, sys.argv[3])
        from vectra._internal import errors
        from vectra._internal.packages import records
        from vectra._internal.rtl.inputs import source_list, sort_packages
        from vectra._internal.rtl.slang import run_slang

        offline = records.Ref("public.offline.rtl/v1")
        assert str(offline) == "public.offline.rtl/v1"
        assert callable(source_list) and callable(run_slang) and callable(sort_packages)
        assert {"pyslang", "networkx", "typer", "conan", "yaml", "pydantic"}.isdisjoint(sys.modules)

        from vectra import api
        from vectra.api import ComponentKind, PackageRecipe, RtlRecipe

        assert set(api.__all__) == {"ComponentKind", "PackageRecipe", "RtlRecipe"}
        assert issubclass(RtlRecipe, PackageRecipe)
        assert RtlRecipe.component_kind is ComponentKind.SOFT_IP
        assert not hasattr(PackageRecipe, "publish")
        assert not hasattr(api.records, "Record")
        removed = ("catalog", "config", "edam", "errors", "install", "rtl", "slang", "workspace")
        for module in removed:
            assert find_spec(f"vectra.api.{module}") is None
        extra = {"typer", "pyslang", "edalize", "networkx", "pydantic", "pathspec"}
        assert extra.isdisjoint(sys.modules)

        from vectra._internal.packages import catalog

        manifest: dict[str, records.JSON] = {"views": ["rtl", "timing"]}
        instance = catalog.Catalog(Path(sys.argv[1]))
        recipe = instance.read_recipe(Path(sys.argv[2]))
        assert isinstance(recipe, PackageRecipe)
        record = instance.publish(recipe, payload=manifest)
        stored = instance.get(record.ref)
        assert stored.ref == record.ref
        assert stored.payload["views"] == ("rtl", "timing")
        assert manifest == {"views": ["rtl", "timing"]}
        try:
            instance.get(records.Ref("public.absent.rtl/v1"))
        except errors.NotFound:
            pass
        else:
            raise AssertionError("Expected a missing package error")

        assert "dulwich" not in sys.modules, "Conan source retrieval uses its native Git helper"
    """)
    result = subprocess.run(  # noqa: S603 - fixed script with the current Python interpreter
        [
            sys.executable,
            "-I",
            "-c",
            code,
            str(catalog._client.home),
            str(recipe),
            str(Path(__file__).resolve().parents[1] / "src"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr
