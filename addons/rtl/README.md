# Vectra RTL

This optional Python package adds RTL recipes, source lists, package sorting
and Slang checks to Vectra. The core can resolve and publish other types of
components without installing PySlang.

Use `uv sync --frozen` at the repository root for development. Build both
wheels with `uv build --all-packages`. In a flow environment install the
matching core and add-on wheels together. Use the `cli` extra for Typer
commands, `vectra-rtl[slang]` for optional checks and `vectra-rtl[edalize]`
for [simulation, lint and custom tools](../../docs/rtl/edalize.md). The [quickstart](../../docs/rtl/README.md) runs the example flow.

## Upgrading a flow

1. Install the add-on wherever Conan evaluates RTL recipes, including CI.
   Import `RtlRecipe` from `vectra_rtl.recipes`, `RtlContext` from
   `vectra_rtl.context`. The
   [RTL API](../../docs/api/rtl.md) describes source generation and CLI registration.
2. Republish RTL primaries with the updated imports. The default `RtlPackage`
   uses format `1.0`. It records the classification in `payload.rtl_kind`
   and reserves `payload.rtl` for the fixed top. Keep compilation settings in `sources.yaml`. An old Conan recipe importing a removed module can fail
   to load before its metadata is available.
3. Refresh the consumer's Conan lock for the new primary revision. Rebuild
   downstream results for that exact revision and regenerate affected
   `components.lock` selections. The lock format is unchanged.

Components that only contribute models can inherit `RtlModelsRecipe` and
declare a separate package type. The stub technology library uses
`Stage("technology", TechnologyLibrary, StageContext)`. Its physical
views belong to `TechnologyLibrary`. The add-on resolves models through
`source_list(catalog, library.ref)`.

The flow's `stage.result` selects the reader for source resolution. For instance, a technology library
may declare format `2.1` while ordinary RTL stays at `1.0`. Use the specialized
reader for that package. Loading it through the generic `1.x` reader fails.

Python distribution versions, Conan release coordinates and
[package format versions](../../docs/advanced/stages.md#version-a-result)
are independent. A Python upgrade alone does not require a new schema.
