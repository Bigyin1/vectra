# Define a transformation

Use a result class to describe what the next tool can read. The example
counts the files supplied by a scripts package and publishes a text report.

```python
from pathlib import Path

from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Artifact, Context, Package, Result


class Inventory(Package):
    schema_version = "1.0"
    report = Artifact("report")


def inventory(ctx: Context, directory: Path) -> Result:
    scripts = ctx.dependencies["backend-scripts"]
    path = directory / "inventory.txt"
    path.write_text(str(len(scripts.files)))
    return Inventory.create(report=path)


class Recipe(PackageRecipe):
    name = "scripts-inventory"
    version = "1.0"
    requires = ("backend-scripts/1.0",)
    result = Inventory
    context_type = Context
    transform = staticmethod(inventory)
```

Put the class and transformation in an installed flow module when sharing
them across recipes. Consumers can retrieve `ctx.dependencies.one(Inventory).report`.
For pre-existing files omit `transform`, declare `artifacts` keyed by role and publish
with `catalog.prepare(recipe).publish()`.

## Version a result

Declare `schema_version` on the result class. Increment the minor version
for compatible additions and the major version when a field is renamed,
removed or changes meaning. Readers accept any minor in the same major.
Accessing a required field absent in an older result fails at that point.
An absent or incompatible schema fails when requesting the typed package.
No alternate release is selected.

[Result fields](../api/runtime.md#package) · [Recipe API](../api/recipes.md)
