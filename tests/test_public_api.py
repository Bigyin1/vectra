"""Public domain models import without Conan; the adapter is loaded explicitly."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from textwrap import dedent

from tests.fixture_publication import create_lockfile
from vectra.api.catalog import Catalog


def test_public_models_import_independently_of_conan(catalog: Catalog, tmp_path: Path) -> None:
    recipe = tmp_path / "conanfile.py"
    recipe.write_text(
        "from vectra.api.recipes import PackageRecipe\nclass Project(PackageRecipe):\n"
        '    name = "public.rtl.rtl.default"\n    version = "v1"\n'
    )
    create_lockfile(catalog, tmp_path)
    code = dedent("""
        import sys
        from importlib.util import find_spec
        from pathlib import Path

        sys.path.insert(0, sys.argv[3])
        from vectra import api

        assert "pydantic" not in sys.modules
        assert "networkx" not in sys.modules
        assert "conan" not in sys.modules

        from vectra.api import errors

        assert "vectra.api.records" not in sys.modules
        assert "pydantic" not in sys.modules
        assert "conan" not in sys.modules

        from vectra.api import records

        assert "networkx" not in sys.modules
        assert "pydantic" not in sys.modules

        offline = records.Ref("public.offline.rtl.default/v1")
        assert str(offline) == "public.offline.rtl.default/v1"
        assert "conan" not in sys.modules

        from vectra_rtl import RtlPackage, source_list

        assert "networkx" not in sys.modules
        assert "pydantic" not in sys.modules
        assert callable(source_list) and callable(RtlPackage.sources)
        assert find_spec("vectra.api.graph") is None
        assert not hasattr(records, "InstalledRecord")
        assert "conan" not in sys.modules

        from vectra_rtl import sort_packages
        assert callable(sort_packages)
        assert find_spec("vectra_rtl.slang") is None
        assert {"pyslang", "networkx", "typer", "conan", "yaml"}.isdisjoint(sys.modules)

        from vectra.api import catalog
        from vectra.api.recipes import PackageRecipe
        from vectra_rtl.recipes import RtlRecipe
        from vectra.api.workspace import Workspace

        assert issubclass(RtlRecipe, PackageRecipe)
        assert callable(Workspace.open)
        assert {"typer", "pyslang"}.isdisjoint(sys.modules)

        manifest: dict[str, records.JSON] = {"views": ["rtl", "timing"]}
        instance = catalog.Catalog(Path(sys.argv[1]))
        recipe = instance.read_recipe(Path(sys.argv[2]))
        assert isinstance(recipe, PackageRecipe)
        from vectra.api.runtime import StageResult
        record = instance.context(recipe).publish(StageResult({}, manifest))
        stored = instance.get(record.ref)
        assert stored.ref == record.ref
        assert stored.payload["views"] == ("rtl", "timing")
        assert manifest == {"views": ["rtl", "timing"]}
        try:
            instance.get(records.Ref("public.absent.rtl.default/v1"))
        except errors.NotFound:
            pass
        else:
            raise AssertionError("Domain errors must use the public error contract")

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
