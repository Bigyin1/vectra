"""Adjust settings in temporary projects used by RTL tests."""

from pathlib import Path

import yaml  # type: ignore[import-untyped]


def set_options(root: Path, **options: bool) -> None:
    manifest = root / "sources.yaml"
    data = yaml.safe_load(manifest.read_text())
    manifest.write_text(yaml.safe_dump({**data, **options}, sort_keys=False))
