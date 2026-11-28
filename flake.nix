{
  description = "Experimental RTL-to-GDS flow with Nix and Python";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/94c3211b0ee8ba969a3f12eb4aff8ba0f72971dd";
    # This revision provides a Verilator build that works on Darwin.
    verilatorPkgs.url = "github:NixOS/nixpkgs/73e728ddb6b7a12d18808f510813a13ee1fe4cce";

  };

  outputs =
    {
      nixpkgs,
      verilatorPkgs,
      ...
    }:
    let
      inherit (nixpkgs) lib;
      mkStage = import ./nix/stage;
      systems = [
        "aarch64-darwin"
        "aarch64-linux"
        "x86_64-linux"
      ];
      perSystem = lib.genAttrs systems (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          python = import ./nix/python.nix { inherit pkgs; };
          projectFor =
            verilatorPackage:
            import ./nix/flow {
              inherit pkgs verilatorPackage;
              mkStage = mkStage {
                inherit pkgs;
                python = python.runtime;
              };
            };
          mkProject = projectFor verilatorPkgs.legacyPackages.${system}.verilator;
          examples = import ./examples { inherit lib mkProject; };
          app = {
            type = "app";
            program = "${python.package}/bin/coreref-flow";
            meta.description = "Build and inspect the experimental flow";
          };
        in
        {
          packages = {
            default = python.package;
          }
          // examples.packages;
          apps = {
            default = app;
            flow = app;
          };
          devShells.default = pkgs.mkShell {
            packages = [
              python.development
              pkgs.curl
              pkgs.git
              pkgs.jq
              pkgs.ruff
              pkgs.nixfmt
            ];
          };
          checks = import ./tests/nix {
            inherit
              pkgs
              mkStage
              mkProject
              projectFor
              python
              examples
              ;
          };
        }
      );
    in
    {
      packages = lib.mapAttrs (_: system: system.packages) perSystem;
      apps = lib.mapAttrs (_: system: system.apps) perSystem;
      devShells = lib.mapAttrs (_: system: system.devShells) perSystem;
      checks = lib.mapAttrs (_: system: system.checks) perSystem;
    };
}
