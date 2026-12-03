{
  flow,
  synthesis,
  scan,
  scripts,
  ...
}:
flow.lib.mkFlake (
  system:
  let
    synth = synthesis.legacyPackages.${system}.release;
    scanResult = scan.legacyPackages.${system}.release;
    inherit (synth.primary.dependencies) techlib small large;
    tcl = scripts.legacyPackages.${system}.release;
  in
  (flow.lib.forSystem system).mkStage {
    stage = "route";
    upstream = {
      synthesis = synth;
      scan = scanResult;
    };
    command = pkgs: "${pkgs.python3}/bin/python3 ${./tool.py}";
    inputs = {
      inherit (synth.artifacts) netlist;
      scanTcl =
        if scanResult.upstream.synthesis.identity == synth.identity then
          scanResult.artifacts.tcl
        else
          throw "route: scan Tcl was generated for a different synthesis result";
      technologyGds = techlib.artifacts.gds;
      smallGds = small.artifacts.gds;
      largeGds = large.artifacts.gds;
      scripts = tcl.artifacts.tcl;
    };
    default = "gds";
    files = {
      gds = "soc.gds";
      liberty = "soc.lib";
      lef = "soc.lef";
      netlist = "routed.v";
      atpg = "atpg.json";
    };
  }
)
