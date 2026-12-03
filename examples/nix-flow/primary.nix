inputs@{ self, flow, ... }:
let
  specification = builtins.fromJSON (builtins.readFile "${self}/package.json");
  dependencies = removeAttrs inputs [
    "self"
    "flow"
  ];
in
flow.lib.mkFlake (
  system:
  (flow.lib.forSystem system).mkPrimary (
    removeAttrs specification [ "modules" ]
    // {
      revision = self.rev or null;
      modules =
        if specification ? modules then specification.modules // { root = self.outPath; } else null;
      files = builtins.mapAttrs (_: filename: "${self}/${filename}") specification.files;
      dependencies = builtins.mapAttrs (_: dep: dep.legacyPackages.${system}.release) dependencies;
    }
  )
)
