# Python application and the smaller runtime used by stage derivations.
{ pkgs }:
let
  inherit (pkgs) lib python3Packages;
  inherit (lib) fileset;
  project = (builtins.fromTOML (builtins.readFile ../pyproject.toml)).project;
  sources = fileset.fileFilter (file: !file.hasExt "pyc") ../src;
  package = python3Packages.buildPythonPackage {
    pname = project.name;
    inherit (project) version;
    pyproject = true;
    src = fileset.toSource {
      root = ../.;
      fileset = fileset.unions [
        ../pyproject.toml
        ../README.md
        sources
      ];
    };
    build-system = [ python3Packages.hatchling ];
    dependencies = [ python3Packages.typer ];
    pythonImportsCheck = [ "coreref.cli" ];
  };
  stageSource = fileset.toSource {
    root = ../src;
    fileset = fileset.unions [
      ../src/coreref/_internal/nix_builder.py
      (fileset.intersection sources ../src/coreref/stages)
    ];
  };
  stageModules = python3Packages.toPythonModule (
    pkgs.runCommand "coreref-stage-modules" { } ''
      mkdir -p "$out/${pkgs.python3.sitePackages}"
      cp -R ${stageSource}/. "$out/${pkgs.python3.sitePackages}/"
    ''
  );
in
{
  inherit package;
  runtime = extra: pkgs.python3.withPackages (p: [ stageModules ] ++ extra p);
  development = pkgs.python3.withPackages (p: [
    package
    p.pytest
    p.mypy
  ]);
}
