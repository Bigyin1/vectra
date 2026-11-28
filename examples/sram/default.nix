# SRAM macro factory. Each geometry has its own derivations and module name.
{ mkProject }:
{ depth, width }:
assert builtins.isInt depth && depth >= 2 || throw "sram: depth must be an integer >= 2";
assert builtins.isInt width && width >= 1 || throw "sram: width must be an integer >= 1";
let
  size = "${toString depth}x${toString width}";
in
mkProject {
  name = "sram-${size}";
  source = ./.;
  profile = "memory";
  memory = {
    template = ./memory.v.in;
    testbench = ./testbench.sv;
  };
  backend.constraints = ./constraints.sdc;
  parameters = {
    inherit depth width;
    top = "sram_${size}";
  };
}
