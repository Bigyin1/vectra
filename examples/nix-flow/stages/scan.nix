{ flow, synthesis, ... }:
flow.lib.mkFlake (
  system:
  let
    synth = synthesis.legacyPackages.${system}.release;
  in
  (flow.lib.forSystem system).mkStage {
    stage = "scan";
    upstream.synthesis = synth;
    tool = ./tool.py;
    inputs = { inherit (synth.artifacts) netlist; };
    default = "tcl";
    files.tcl = "scan.tcl";
  }
)
