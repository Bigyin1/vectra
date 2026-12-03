{ flow, route, ... }:
flow.lib.mkFlake (
  system:
  let
    layout = route.legacyPackages.${system}.release;
  in
  (flow.lib.forSystem system).mkStage {
    stage = "vectors";
    upstream.route = layout;
    command = pkgs: "${pkgs.python3}/bin/python3 ${./tool.py}";
    inputs = { inherit (layout.artifacts) netlist atpg; };
    default = "vectors";
    files.vectors = "vectors.json";
  }
)
