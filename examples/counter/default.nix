# Counter macro with fixed RTL options for each implementation.
{ mkProject, mkIncrement }:
{ step }:
mkProject {
  name = "counter";
  source = ./.;
  profile = "macro";
  parameters = {
    inherit step;
    top = "counter";
    defines = [ "COUNTER_RESET=0" ];
    verificationDefines = [ "TB_COUNTER_STEP=${toString step}" ];
  };
  rtl = {
    sources = [ ./rtl/rtl.v ];
    testbench = ./rtl/testbench.sv;
  };
  dft = {
    enabled = true;
    script = ./dft/run.tcl;
  };
  backend.constraints = ./be/constraints.sdc;
  dependencies = [ (mkIncrement { inherit step; }).component ];
}
