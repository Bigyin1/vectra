# Architecture and decisions

- **Conan owns the dependency graph.** Each recipe declares its immediate
  inputs. A package version, a recipe revision and an option-dependent
  binary identity have different purposes. The lock pins recipe revisions.
- **The flow owns compatibility.** Explicit requirements choose results.
  An ancestry query checks reachability in the resolved graph. It cannot
  prove which files the tool read or certify binary equivalence.
- **One context per invocation.** Development tools and transformations use
  the same dependency API. Optional development inputs are root-only.
- **The publication stores data.** Artifact roles and JSON metadata travel
  with the recipe. A flow installed in the consumer environment provides
  the typed reader and declares its schema version.
- **RTL is optional.** The add-on traverses RTL-capable dependencies and
  prepares compiler inputs. A physical tool can request additional
  dependencies directly from the same graph.

[Code map](development.md) · [API](api/README.md)
