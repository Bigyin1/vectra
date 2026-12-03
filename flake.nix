{
  description = "Nix library for Vectra component releases";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/94c3211b0ee8ba969a3f12eb4aff8ba0f72971dd";

  outputs =
    { nixpkgs, ... }:
    let
      systems = [
        "aarch64-darwin"
        "aarch64-linux"
        "x86_64-linux"
      ];
    in
    {
      lib = {
        forSystem = system: import ./nix/releases.nix { pkgs = nixpkgs.legacyPackages.${system}; };
        mkFlake =
          makeRelease:
          let
            releases = nixpkgs.lib.genAttrs systems makeRelease;
          in
          {
            packages = builtins.mapAttrs (_: release: release.packages) releases;
            legacyPackages = builtins.mapAttrs (_: release: { inherit release; }) releases;
          };
      };
    };
}
