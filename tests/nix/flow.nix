# Check the same project functions that supply the public flake targets.
{
  pkgs,
  mkProject,
  projectFor,
  examples,
}:
let
  inherit (pkgs) lib;
  inherit (examples) soc mkSram;
  counter = examples.counters.plus-1;
  counterPlusThree = examples.counters.plus-3;
  alternateRtl = examples.mkIncrement { step = 2; };
  socPlusThree = examples.mkSoc { counterStep = 3; };
  ready = soc.packages;
  overrideProject = overrides: config: mkProject (lib.recursiveUpdate config overrides);
  counterWith =
    overrides:
    import ../../examples/counter {
      mkProject = overrideProject overrides;
      inherit (examples) mkIncrement;
    } { step = 1; };
  socWith =
    overrides:
    import ../../examples/soc {
      mkProject = overrideProject overrides;
      inherit (examples) mkCounter mkSram statusRegister;
    } { };
  missingScript = ./missing-dft-script;
  statusWithoutDft = import ../../examples/status-register {
    mkProject = overrideProject { dft.script = missingScript; };
    inherit (examples) increment;
  };
  conflictingDefines = socWith { parameters.defines = [ "COUNTER_RESET=99" ]; };
  otherReset = counterWith { parameters.defines = [ "COUNTER_RESET=7" ]; };
  suppliedStub = builtins.toFile "counter.v" "module counter(input clk, reset, enable, output [7:0] value); endmodule";
  vendorCounter = counterWith { rtl.blackbox = suppliedStub; };
  vendorSoc = socWith { dependencies = [ vendorCounter.component ]; };
  failingScript = builtins.toFile "broken-dft.tcl" ''error "DFT fixture error"'';
  withoutDft = map (overrides: (socWith overrides).packages) [
    {
      dft = {
        enabled = false;
        script = failingScript;
      };
    }
    { dft.script = missingScript; }
  ];
  broken = socWith { dft.script = failingScript; };
  changed = (socWith { backend.scripts.place = ./variants/place.tcl; }).packages;
  changedVerilator =
    (import ../../examples/soc {
      mkProject = projectFor (pkgs.writeShellScriptBin "verilator" "exit 1");
      inherit (examples) mkCounter mkSram statusRegister;
    } { }).packages;
  first = examples.memories."4x4".component;
  memory = examples.memories."4x4".packages.rtl;
  custom = mkSram {
    depth = 5;
    width = 3;
  };
  invalid = mkSram {
    depth = 1;
    width = 4;
  };
  plan = stage: builtins.fromJSON (builtins.unsafeDiscardStringContext stage.stagePlan);
  synth = (plan ready.synth).inputs.rtl;
  lintFiles = (plan ready.lint-physical).inputs;
  simulationRtl = plan ready.rtl;
  dftFiles = (plan ready.dft).inputs;
  checkCounterNetlist =
    variant:
    let
      inherit (variant) component;
      inherit (component.parameters) step;
      netlist = variant.packages.netlist;
    in
    pkgs.runCommand "check-counter-plus-${toString step}-netlist"
      { nativeBuildInputs = [ pkgs.yosys ]; }
      ''
        yosys -Q -p "
          read_liberty -ignore_miss_func -ignore_miss_dir ${component.parameters.platform}/lib/NangateOpenCellLibrary_typical.lib
          read_verilog ${netlist}/netlist.v
          prep -flatten -top counter
          sat -seq 2 -set reset 1 -prove-skip 1 -prove value 0 -verify
          sat -seq 3 -set reset 0 -set-at 1 reset 1 -set enable 1 -prove-skip 2 -prove value ${toString step} -verify
          sat -seq 4 -set reset 0 -set-at 1 reset 1 -set enable 1 -prove-skip 3 -prove value ${toString (2 * step)} -verify
        " > "$out"
      '';
in
{
  route-graph =
    assert import ./component-selection.nix { inherit lib; };
    assert lib.hasSuffix "-soc-dft/hdl" synth;
    assert lib.hasSuffix "-run.tcl" dftFiles.script;
    assert
      builtins.attrNames (plan ready.simulate).inputs == [
        "rtl"
        "testbench"
      ];
    assert (plan ready.netlist).inputs."macros/counter/rtl" == (counter.component).views.rtl;
    assert lib.hasSuffix "-sram-4x4-model/hdl" (plan ready.netlist).inputs."macros/sram-4x4/rtl";
    assert (plan vendorSoc.packages.netlist).inputs."macros/counter/rtl" == suppliedStub;
    assert otherReset.packages.rtl.drvPath != counter.packages.rtl.drvPath;
    assert otherReset.packages.netlist.drvPath != counter.packages.netlist.drvPath;
    assert (plan conflictingDefines.packages.rtl).inputs == simulationRtl.inputs;
    assert (plan ready.simulate).inputs.rtl == "${ready.rtl}/hdl";
    assert (plan ready.lint).inputs.rtl == "${ready.rtl}/hdl";
    assert lib.hasSuffix "-soc-dft-simulation/hdl" (plan ready.simulate-dft).inputs.rtl;
    assert lib.hasSuffix "-soc-dft/hdl" (plan broken.packages.synth).inputs.rtl;
    assert lib.all (
      packages: (plan packages.synth).inputs.rtl == "${packages.rtl-synthesis-input}/hdl"
    ) withoutDft;
    assert lib.all (
      packages: !(packages ? dft) && !(packages ? simulate-dft) && packages ? simulate
    ) withoutDft;
    assert !((statusWithoutDft.component).views ? dft);
    assert lib.hasSuffix "-soc-check-netlist" (builtins.head (plan ready.floorplan).orderOnly);
    assert lib.all
      (output: ready.${output}.outputName == output && ready.${output}.drvPath == ready.route.drvPath)
      [
        "lef"
        "liberty"
        "spef"
      ];
    assert
      builtins.attrNames lintFiles == [
        "macros/counter/abstract.lef"
        "macros/counter/timing.lib"
        "macros/sram-4x4/abstract.lef"
        "macros/sram-4x4/timing.lib"
        "macros/sram-8x8/abstract.lef"
        "macros/sram-8x8/timing.lib"
        "rtl"
      ];
    assert
      (builtins.filter (lib.hasPrefix "sources/") (
        builtins.attrNames (plan ready.rtl-synthesis-input).inputs
      )) == [
        "sources/000000-increment/000000/step_one.v"
        "sources/000000-increment/000001/increment.v"
        "sources/000001-status-register/000000/rtl.v"
      ];
    assert lintFiles.rtl == "${ready.rtl-synthesis-input}/hdl";
    assert lib.hasSuffix "/dft_module.v" dftFiles."sources/000001-status-register";
    assert builtins.elem (counter.component).views.rtl (builtins.attrValues simulationRtl.inputs);
    assert
      builtins.attrNames (plan alternateRtl.packages.rtl).inputs == [
        "files/000000/step_two.v"
        "files/000001/increment.v"
      ];
    assert (plan alternateRtl.packages.simulate).configuration.defines == [ "TB_STEP=2" ];
    assert
      map builtins.baseNameOf (alternateRtl.component).views.rtl == [
        "step_two.v"
        "increment.v"
      ];
    assert first.views.rtl == "${memory}/hdl";
    assert memory.drvPath != examples.memories."8x8".packages.rtl.drvPath;
    assert
      (plan examples.memories."4x4".packages.simulate).configuration == {
        depth = 4;
        width = 4;
        top = "sram_4x4";
      };
    assert (custom.component).views.rtl == "${custom.packages.rtl}/hdl";
    assert
      (plan custom.packages.simulate).configuration == {
        depth = 5;
        width = 3;
        top = "sram_5x3";
      };
    assert !(builtins.tryEval invalid).success;
    assert simulationRtl.configuration.defines == [ ];
    assert (plan ready.dft).configuration.defines == [ ];
    assert (plan ready.simulate).configuration.defines == [ "TB_COUNTER_STEP=1" ];
    assert
      (plan ready.simulate-dft).configuration.defines == [
        "TB_COUNTER_STEP=1"
        "COREREF_DFT"
      ];
    assert counter.packages.rtl.drvPath != counterPlusThree.packages.rtl.drvPath;
    assert counter.packages.gds.drvPath != counterPlusThree.packages.gds.drvPath;
    assert
      (plan socPlusThree.packages.netlist).inputs."macros/counter/rtl" == (counterPlusThree.component)
      .views.rtl;
    assert
      builtins.attrNames (plan ready.gds).inputs == [
        "final.def"
        "macros/counter.gds"
        "macros/counter.lef"
        "macros/sram-4x4.gds"
        "macros/sram-4x4.lef"
        "macros/sram-8x8.gds"
        "macros/sram-8x8.lef"
      ];
    assert lib.all (target: ready.${target}.drvPath == changedVerilator.${target}.drvPath) [
      "rtl"
      "dft"
      "netlist"
      "gds"
    ];
    assert lib.all (target: ready.${target}.drvPath != changedVerilator.${target}.drvPath) [
      "lint"
      "simulate"
      "simulate-dft"
    ];
    assert lib.all (target: ready.${target}.drvPath == changed.${target}.drvPath) [
      "rtl"
      "dft"
      "netlist"
      "floorplan"
    ];
    assert lib.all (target: ready.${target}.drvPath != changed.${target}.drvPath) [
      "place"
      "cts"
      "route"
      "gds"
    ];
    pkgs.runCommand "coreref-route-graph" { } "touch $out";

  rtl-and-dft = pkgs.runCommand "coreref-rtl-and-dft" { } ''
    grep -F 'PASS increment' ${examples.increment.packages.simulate}/simulation.log
    test -s ${examples.statusRegister.packages.simulate}/simulation.log
    test -s ${counter.packages.simulate}/simulation.log
    test -s ${counterPlusThree.packages.simulate}/simulation.log
    grep -F 'PASS SoC' ${ready.simulate}/simulation.log
    grep -F 'PASS SoC' ${ready.simulate-dft}/simulation.log
    grep -F 'PASS SoC' ${conflictingDefines.packages.simulate}/simulation.log
    grep -F 'PASS SoC' ${conflictingDefines.packages.simulate-dft}/simulation.log
    grep -F 'PASS SoC' ${socPlusThree.packages.simulate}/simulation.log
    grep -F 'PASS SoC' ${socPlusThree.packages.simulate-dft}/simulation.log
    test -s ${checkCounterNetlist counter}
    test -s ${checkCounterNetlist counterPlusThree}
    test "$(grep -rF 'module increment(' ${ready.rtl}/hdl | wc -l)" -eq 1
    test "$(grep -rF 'module increment(' ${ready.dft}/hdl | wc -l)" -eq 1
    grep -rF 'module sram_4x4' ${ready.rtl}/hdl
    grep -rF 'module sram_8x8' ${ready.rtl}/hdl
    grep -rF 'define DEMO_SCAN' ${ready.dft}/hdl
    if grep -qrE 'module (counter|sram_[48]x[48])' ${ready.dft}/hdl; then
      echo 'DFT output includes the physical macro RTL' >&2
      exit 1
    fi
    touch "$out"
  '';
}
// lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
  physical = pkgs.runCommand "coreref-physical" { } ''
    test "$(od -An -tx1 -N4 ${ready.gds}/final.gds | tr -d '[:space:]')" = 00060002
    test -s ${ready.floorplan}/floorplan.odb
    test -s ${ready.lef}/abstract.lef
    test -s ${ready.liberty}/timing.lib
    test -s ${ready.spef}/parasitics.spef
    grep -F 'macros/counter/abstract.lef' ${ready.lint-physical}/inputs.json
    grep -F 'macros/sram-4x4/timing.lib' ${ready.lint-physical}/inputs.json
    grep -F 'macros/sram-8x8/timing.lib' ${ready.lint-physical}/inputs.json
    touch "$out"
  '';
}
