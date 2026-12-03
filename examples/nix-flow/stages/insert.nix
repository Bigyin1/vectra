{ flow, rtl, ... }:
flow.lib.mkFlake (
  system:
  let
    source = rtl.legacyPackages.${system}.release;
  in
  (flow.lib.forSystem system).mkStage {
    stage = "dft-insertion";
    upstream.rtl = source;
    tool = ./tool.py;
    inputs = {
      inherit (source.artifacts) rtl;
      stdlib = source.primary.dependencies.stdlib.artifacts.rtl;
    };
    default = "rtl";
    files.rtl = "dft.sv";
  }
)
