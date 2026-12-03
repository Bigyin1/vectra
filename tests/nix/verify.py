"""Check the artifacts produced by a distributed Nix run."""

import json
import sys
from pathlib import Path


def main(netlist: Path, gds: Path, vectors: Path) -> None:
    receipts = [
        json.loads((directory / "release.json").read_text(encoding="utf-8"))
        for directory in (netlist, gds, vectors)
    ]
    primary = receipts[0]["primary"]
    assert primary["name"] == "demo.soc"
    assert primary["version"] == "1.0"
    assert primary["revision"]
    assert all(receipt["primary"] == primary for receipt in receipts)
    assert list(receipts[1]["upstream"]) == ["scan", "synthesis"]

    synth_inputs = json.loads((netlist / "netlist.v").read_text())["inputs"]
    assert synth_inputs["rtl"]["file"] == "dft.sv"
    assert synth_inputs["scripts"]["file"] == "common.tcl"
    assert synth_inputs["smallLiberty"]["file"] == "sram-256x32.lib"
    assert synth_inputs["largeLiberty"]["file"] == "sram-512x64.lib"
    route_inputs = json.loads((gds / "soc.gds").read_text())["inputs"]
    assert route_inputs["scanTcl"]["file"] == "scan.tcl"
    assert route_inputs["technologyGds"]["file"] == "techlib.gds"
    vector_inputs = json.loads((vectors / "vectors.json").read_text())["inputs"]
    assert vector_inputs["netlist"]["file"] == "routed.v"
    assert vector_inputs["atpg"]["file"] == "atpg.json"


if __name__ == "__main__":
    main(*(Path(value) for value in sys.argv[1:]))
