"""One canonical text format for package references and native transport adaptation."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from unittest.mock import patch

import pytest

from vectra._internal.errors import InvalidPackage
from vectra._internal.packages.records import Ref
from vectra._internal.packages.references import from_conan_reference


@pytest.mark.parametrize(
    "value",
    [
        "soc.cpu.rtl/1.0",
        "soc.cpu_core.be.lib-lef/2.0#abc123",
        "shared.stdlib/1.0",
        "pdk.techlib-n5/2.0#abc123",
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
        "cpu/1.0",
        "-soc.cpu/1.0",
        f"soc.{'a' * 101}/1.0",
        "soc.Cpu/1.0",
        "soc.a b/1.0",
        "soc.cpu/*",
        "soc.cpu/1.0#a#b",
        "soc.cpu/1.0#a/b",
        "soc.cpu/1.0#a\nb",
        "soc.cpu.alu.be.lib-lef/1.0",
        "shared.stdlib/[>=1.0 <2.0]",
        "soc.cpu.rtl/1.0#",
        "soc.cpu.rtl/1.0#latest",
        "soc.cpu.rtl/1.0#*",
        "soc.cpu.rtl/1.0#abc%123",
        "soc.cpu..be.lib-lef/1.0",
        "soc.cpu.alu.be.lib-lef.extra/1.0",
        "soc.cpu.be.lib-lef..corner.tt/1.0",
        "soc.cpu.rtl/1.0@user/channel",
    ],
)
def test_parse_rejects_noncanonical_or_floating_revisions(value: str) -> None:
    with pytest.raises(InvalidPackage, match="Expected namespace"):
        Ref(value)


@pytest.mark.parametrize(
    "fields",
    [
        {"component": "cpu.alu"},
        {"namespace": "soc.cpu"},
        {"team": "rtl.default"},
        {"type": "default.extra"},
        {"version": "1.0#abc123"},
    ],
)
def test_from_fields_does_not_reinterpret_embedded_separators(fields: dict[str, str]) -> None:
    coordinates = {
        "namespace": "soc",
        "component": "cpu",
        "team": "rtl",
        "type": "default",
        "version": "1.0",
    }
    with pytest.raises(InvalidPackage):
        Ref.from_fields(**(coordinates | fields))


def test_from_fields_requires_an_exact_version() -> None:
    with pytest.raises(InvalidPackage, match="requires a version"):
        Ref.from_fields("soc", "cpu")


def test_reference_remains_immutable_and_hashable() -> None:
    ref = Ref(reference="soc.cpu.rtl/1.0#first")
    assert Ref.from_fields(**ref.to_dict()) == ref
    assert repr(ref) == "Ref('soc.cpu.rtl/1.0#first')"
    entries = {ref: "published"}
    with pytest.raises(FrozenInstanceError):
        ref.reference = "soc.cpu.rtl/1.0#second"  # type: ignore[misc]
    assert entries[Ref(str(ref))] == "published"
    assert ref.without_revision() not in entries
