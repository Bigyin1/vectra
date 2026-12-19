"""One canonical text format for public references and native transport adaptation."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from unittest.mock import patch

import pytest

from vectra._internal.packages.references import from_conan_reference
from vectra.api.errors import InvalidPackage
from vectra.api.records import Ref


@pytest.mark.parametrize(
    "value",
    [
        "soc.cpu..be.lib-lef/2.0#abc123",
        "fifo/1.0",
        "common-fifo/1.0",
        "tech+models/1.0",
    ],
)
def test_parse_round_trip_without_conan_calls(value: str) -> None:
    with patch("vectra._internal.conan.commands.ConanAPI", side_effect=AssertionError("Conan")):
        ref = Ref(value)
        assert str(ref) == value
        assert Ref(str(ref.without_revision())) == ref.without_revision()
        assert from_conan_reference(value + "%123.0") == ref


@pytest.mark.parametrize(
    "value",
    [
        "",
        "shared.stdlib/[>=1.0 <2.0]",
        "cpu/1.0#latest",
        "cpu/1.0#abc%123",
        "-invalid/1.0",
        "Upper/1.0",
        "cpu/a b",
        "cpu/*",
        "a" * 102 + "/1.0",
        "soc.cpu.rtl.default/1.0@user/channel",
    ],
)
def test_parse_rejects_noncanonical_or_floating_revisions(value: str) -> None:
    with pytest.raises(InvalidPackage, match="Expected name/version"):
        Ref(value)


def test_conan_user_channels_are_unsupported() -> None:
    with pytest.raises(InvalidPackage):
        from_conan_reference("ordinary-library/1.0@user/channel")


@pytest.mark.parametrize(
    "fields",
    [
        {"name": "foo/bar"},
        {"version": "with/slash"},
        {"version": "1.0#abc123"},
        {"version": ""},
    ],
)
def test_from_fields_does_not_reinterpret_embedded_separators(fields: dict[str, str]) -> None:
    coordinates = {"name": "soc.cpu.rtl.default", "version": "1.0"}
    with pytest.raises(InvalidPackage):
        Ref.from_fields(**(coordinates | fields))


def test_reference_remains_immutable_and_hashable() -> None:
    ref = Ref(reference="soc.cpu.rtl.default/1.0#first")
    entries = {ref: "published"}
    with pytest.raises(FrozenInstanceError):
        ref.reference = "soc.cpu.rtl.default/1.0#second"  # type: ignore[misc]
    assert entries[Ref(str(ref))] == "published"
    assert ref.without_revision() not in entries
