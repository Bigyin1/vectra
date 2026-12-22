# Vectra RTL

This optional Python package adds RTL recipes, source lists, package sorting
and Slang checks to Vectra. The core can resolve and publish other types of
packages without installing PySlang.

Use `uv sync --frozen` at the repository root for development. Build the workspace
wheels with `uv build --all-packages`. In a flow environment install the
matching core and extension wheels together. Use the `cli` extra for Typer
commands and `vectra-rtl[slang]` for optional checks. The [quickstart](../../docs/rtl/README.md) runs the example flow.

## Upgrading a flow

1. Install the extension wherever Conan evaluates RTL recipes, including CI.
   Import `RtlRecipe` from `vectra_rtl.recipes`, `RtlContext` from
   `vectra_rtl.context`. The
   [RTL API](../../docs/api/rtl.md) describes source generation and CLI registration.
2. Republish RTL packages with the updated imports. The default `RtlSources`
   uses format `1.0`. Set `fixed_top = True` on a recipe to publish its fixed top.
   The consuming flow chooses graph filters through `RtlResolver`.
   Keep compilation settings in `sources.yaml`. An old Conan recipe importing a removed module can fail
   to load before its metadata is available.
3. Refresh each consumer's `conan.lock` for the new RTL revision and
   rebuild downstream results against it.

Packages that only contribute models can inherit `RtlModelsRecipe` and
include `RtlSources` in the tuple of published interfaces. Other file
formats can use an [RTL provider](../../docs/api/rtl.md#adapt-another-format)
supplied by the consumer.

The consumer's typed Input selects the reader for source resolution. For instance, a technology library
may declare format `2.1` while ordinary RTL stays at `1.0`. Use the specialized
reader for that package. Loading it through the generic `1.x` reader fails.

Python distribution versions, Conan release coordinates and
[package format versions](../../docs/advanced/stages.md#version-a-result)
are independent. A Python upgrade alone does not require a new schema.
