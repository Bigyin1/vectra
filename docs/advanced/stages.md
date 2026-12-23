# Define a transformation

Use a result class to describe what the next tool can read. The example
counts the files supplied by a scripts package and publishes a text report.

```python
from pathlib import Path

from vectra.api.recipes import PackageRecipe
from vectra.api.runtime import Artifact, Context, Interface, Result


class Inventory(Interface):
    id = "example.inventory"
    version = "1.0"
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
    transform = staticmethod(inventory)
```

The function accepts the base `Context`. For specialized inputs, use
[a typed transformation](../api/recipes.md#transformation).

Put the class and transformation in an installed flow module when sharing
them across recipes. Consumers can retrieve `ctx.dependencies.one(Inventory).report`.
For pre-existing files omit `transform`, declare `artifacts` keyed by role and publish
with `catalog.prepare(recipe).publish()`.

## Version a result

Give each individual data format a stable, case-sensitive `id` without whitespace
and a `version` in `major.minor` form. Use the same ID across Python
renames and independent [readers](../api/runtime.md#consumer-defined-readers)
of the same format. Subclasses must explicitly choose their ID even if they
inherit fields. Keep the ID when changing the major of the same format.

Increment the minor version
for compatible additions and the major version when a field is renamed,
removed or changes meaning. Readers accept any minor in the same major by default. Override
`accepts_version(cls, version)` as a class method to set another policy.
Accessing a required field absent in an older result fails at that point.
An absent or incompatible schema fails when requesting the typed package.
No alternate release is selected.

A composite `Package` has no ID or version of its own. Each entry under
`vectra.interfaces` has its own version. Changing a composition in Python
keeps the existing exports readable when their individual contracts match.

[Result fields](../api/runtime.md#package) · [Recipe API](../api/recipes.md)
