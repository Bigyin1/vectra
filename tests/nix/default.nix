# Checks exposed by the root flake.
{
  pkgs,
  mkStage,
  mkProject,
  projectFor,
  python,
  examples,
}:
let
  inherit (pkgs) lib;
  runtime = import ./runtime.nix {
    inherit pkgs;
    coreref = python.package;
  };
  stage = mkStage {
    inherit pkgs;
    python = _: runtime;
  };
  tool = label: pkgs.writeShellScriptBin "stage-tool" "echo ${label}";
  producer = stage {
    name = "coreref-test-produce";
    transform = "coreref_test_stages:produce";
    nativeBuildInputs = [ (tool "producer") ];
    outputs = {
      out = "data.txt";
      summary = "summary.txt";
    };
  };
  consume =
    name: summary:
    stage {
      inherit name;
      transform = "coreref_test_stages:consume";
      nativeBuildInputs = [ (tool "consumer") ];
      inputs."summary.txt" = summary;
      outputs.out = "result.txt";
      configuration.label = "ok";
    };
  materialized = consume "coreref-test-materialized" producer.artifacts.summary;
  consumeDirectories = stage {
    name = "coreref-test-outputs";
    transform = "coreref_test_stages:consume_directories";
    inputs = {
      data = producer.package;
      summary = lib.getOutput "summary" producer.package;
      ordered = [
        producer.package
        (lib.getOutput "summary" producer.package)
      ];
    };
    outputs.out = "result.txt";
  };
  producerDrv = builtins.unsafeDiscardStringContext producer.package.drvPath;
  licensed =
    (import ./licensed.nix {
      inherit pkgs mkStage;
      coreref = python.package;
    }).licensed-test;
  fails = value: !(builtins.tryEval (builtins.deepSeq value true)).success;
  stageWithOutput =
    path:
    stage {
      name = "coreref-test-output-path";
      transform = "coreref_test_stages:produce";
      outputs.out = path;
    };
in
assert fails (consume "coreref-test-invalid" "unbound-file").package.drvPath;
assert lib.all (path: fails (stageWithOutput path).package.drvPath) [
  ""
  "/data.txt"
  "../data.txt"
  "nested//data.txt"
];
assert lib.hasSuffix "/results dir/data.txt" (stageWithOutput "results dir/data.txt").artifacts.out;
assert builtins.hasAttr producerDrv (builtins.getContext materialized.package.stagePlan);
assert licensed.requiredSystemFeatures == [ "coreref-eda-test-v1" ];
assert licensed.__noChroot;
{
  python =
    pkgs.runCommand "coreref-python-checks"
      {
        nativeBuildInputs = [
          python.development
          pkgs.ruff
        ];
        src = lib.fileset.toSource {
          root = ../..;
          fileset = lib.fileset.unions [
            ../../pyproject.toml
            (lib.fileset.fileFilter (file: !file.hasExt "pyc") ../../src)
            (lib.fileset.fileFilter (file: file.hasExt "py") ../.)
          ];
        };
      }
      ''
        cp -R "$src/." .
        ruff check .
        ruff format --check .
        mypy
        pytest
        coreref-flow --help > "$out"
      '';

  stage-graph = pkgs.runCommand "coreref-stage-graph-test" { } ''
    test "$(cat ${materialized.artifacts.out})" = "producer consumer ok"
    test "$(cat ${lib.getOutput "summary" producer.package}/summary.txt)" = "producer"
    test "$(cat ${consumeDirectories.artifacts.out})" = "data producer"
    touch "$out"
  '';
}
// import ./flow.nix {
  inherit
    pkgs
    mkProject
    projectFor
    examples
    ;
}
