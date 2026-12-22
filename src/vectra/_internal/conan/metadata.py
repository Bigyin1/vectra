"""Read the two Vectra documents for one exact Conan binary, without its archive."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from conan.api.model import PkgReference  # type: ignore[import-untyped]
from conan.errors import ConanException  # type: ignore[import-untyped]
from pydantic import BaseModel

from ...api.errors import InvalidPackage
from ..packages.history import History
from ..packages.metadata import BinaryResult
from ..packages.references import Ref
from .output import conan_output

if TYPE_CHECKING:
    from .commands import ConanCommands


class Documents(BaseModel):
    history: History
    result: BinaryResult

    def write(self, directory: Path) -> None:
        folder = directory / "vectra"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "history.json").write_text(self.history.model_dump_json())
        (folder / "result.json").write_text(self.result.model_dump_json())

    @classmethod
    def read(cls, directory: Path, binary: str) -> Documents:
        folder = directory / "vectra"
        data = json.loads((folder / "history.json").read_bytes())
        if not isinstance(data, dict):
            raise InvalidPackage(f"Expected a history object for {binary}")
        return cls(
            history=History.read(data, Ref(binary.partition(":")[0])),
            result=BinaryResult.model_validate_json((folder / "result.json").read_bytes()),
        )


def _cache_path(client: ConanCommands, url: str, binary: str) -> Path:
    key = hashlib.sha256(f"{url} {binary}".encode()).hexdigest()
    return client.home / "vectra" / "metadata" / key


def restore_metadata(client: ConanCommands, binary: str, docs: Documents) -> None:
    """Undo the local export of conflicting metadata for an existing PREV."""
    with conan_output():
        directory = client.api().cache.package_metadata_path(PkgReference.loads(binary))
        docs.write(Path(directory))


def cache_publication(client: ConanCommands, binary: str, docs: Documents) -> None:
    with conan_output():
        (remote,) = client.api().remotes.list(client.require_remote())
        target = _cache_path(client, remote.url, binary)
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as temp:
            _write_snapshot(Path(temp), target, docs)


def _write_snapshot(folder: Path, cache: Path, docs: Documents) -> None:
    snapshot = folder / "validated.json"
    snapshot.write_text(docs.model_dump_json())
    snapshot.replace(cache)


def documents(client: ConanCommands, binary: str, *, refresh: bool = False) -> Documents:
    """Cache only validated metadata, keyed by registry and complete binary identity."""
    pref = PkgReference.loads(binary)
    if not pref.ref.revision or not pref.revision:
        raise InvalidPackage(f"Missing Conan binary for {binary}. Check the profile and options.")
    try:
        with conan_output():
            api = client.api(configure=True)
            if not client.remote:
                return Documents.read(Path(api.cache.package_metadata_path(pref)), binary)
            (remote,) = api.remotes.list(client.remote)
            cache = _cache_path(client, remote.url, binary)
            if not refresh and cache.exists():
                docs = Documents.model_validate_json(cache.read_bytes())
                docs.history._validate()
                return docs
            cache.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=cache.parent) as temp:
                api.download.package_metadata(pref, remote, ["vectra/*"], temp)
                docs = Documents.read(Path(temp) / "metadata", binary)
                _write_snapshot(Path(temp), cache, docs)
                return docs
    except (OSError, ConanException, ValueError, InvalidPackage) as error:
        raise InvalidPackage(
            f"Cannot read Vectra metadata for {binary}: {error}. Republish this configuration."
        ) from error
