{ flow, rtl, ... }:
flow.lib.mkFlake (
  system:
  let
    inherit (flow.lib.forSystem system) mkStage mkSourceList;
    source = rtl.legacyPackages.${system}.release;
  in
  mkStage {
    stage = "dft-insertion";
    upstream.rtl = source;
    command = pkgs: "${pkgs.python3}/bin/python3 ${./tool.py}";
    inputs = {
      inherit (source.artifacts) rtl;
      sourceList = mkSourceList { rtl = source.primary.modules; };
    };
    default = "rtl";
    files.rtl = "dft.sv";
  }
)
