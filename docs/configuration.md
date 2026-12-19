# Project settings in `vectra.yaml`

[Documentation](README.md) · [CLI options](cli.md) · [RTL compilation](rtl/compilation.md)

The stub RTL CLI reads `vectra.yaml` in the invocation directory when
present. Select a different file with `--config PATH` before the subcommand.
Explicit `--log-level` and `--log-file` options take precedence regardless
of argument order. Relative paths start at the working directory.

The [RTL source manifest](rtl/sources-yaml.md) controls file selection,
compilation mode, package ordering and include discovery. A project can
omit `vectra.yaml` when it uses the default logging and flow settings.

## Defaults

An empty file is valid. These are the effective defaults in the stub RTL CLI.
Logging goes to the console unless you set `log_file`.

```yaml
log_level: warning
diagnostics:
  max_items: 12
  max_errors: null
  file_links: null
```

The CLI mirrors stderr to `log_file`. The Python API appends Vectra
log records during RTL resolution. Create the parent directory first.
See [logging](cli.md#logging) for levels and examples.

## Flow settings

Flows can add their own top-level fields to `vectra.yaml`. For example,
a flow can group its settings under a key of its choice.

```yaml
my_flow:
  simulator: xcelium
```

Read these fields through `config.model_extra` after `vectra.api.config.VectraConfig.load(path)`
or `vectra_config(ctx)`. The flow validates its own settings. Vectra still
rejects unknown fields inside `diagnostics`.
A misspelled top-level key is treated as a flow setting.

## Diagnostics

| Setting | Effect |
| --- | --- |
| `diagnostics.max_items` | Bounds previews, examples per error group and warnings in the [Slang report](rtl/slang.md#slang-report). |
| `diagnostics.max_errors` | Limits displayed error groups, starting with input and ordering errors. `null` shows all. Raw compiler previews and API exceptions count individual errors. |
| `diagnostics.file_links` | Enables or disables editor links. `null` lets Vectra choose based on file logging. |

Both numeric limits require positive integers when set. Repeated errors count
once per console group. The Slang report preserves each visible error.
