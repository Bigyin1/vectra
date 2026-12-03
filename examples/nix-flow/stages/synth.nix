{
  flow,
  insertion,
  scripts,
  ...
}:
flow.lib.mkFlake (
  system:
  let
    dft = insertion.legacyPackages.${system}.release;
    inherit (dft.primary.dependencies) techlib small large;
    tcl = scripts.legacyPackages.${system}.release;
  in
  (flow.lib.forSystem system).mkStage {
    stage = "synthesis";
    upstream.insertion = dft;
    command = pkgs: "${pkgs.python3}/bin/python3 ${./tool.py}";
    inputs = {
      rtl = dft.artifacts.rtl;
      liberty = techlib.artifacts.liberty;
      smallLiberty = small.artifacts.liberty;
      largeLiberty = large.artifacts.liberty;
      scripts = tcl.artifacts.tcl;
    };
    default = "netlist";
    files.netlist = "netlist.v";
  }
)
