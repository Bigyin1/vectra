# Integrate the selected counter, hierarchical DFT IP and two SRAM macros.
{
  mkProject,
  mkCounter,
  statusRegister,
  mkSram,
}:
{
  counterStep ? 1,
}:
mkProject {
  name = "soc";
  source = ./.;
  profile = "soc";
  parameters = {
    top = "soc";
    verificationDefines = [ "TB_COUNTER_STEP=${toString counterStep}" ];
    macroPlacement = {
      hard_macro = [
        21
        47
      ];
      cache = [
        116
        47
      ];
      scratch = [
        211
        47
      ];
    };
  };
  rtl = {
    sources = [ ./rtl/rtl.v ];
    testbench = ./rtl/testbench.sv;
  };
  dft = {
    enabled = true;
    script = ./dft/run.tcl;
  };
  backend = {
    constraints = ./be/constraints.sdc;
    scripts.place = ./be/place.tcl;
  };
  dependencies = [
    (mkCounter { step = counterStep; }).component
    statusRegister.component
    (mkSram {
      depth = 4;
      width = 4;
    }).component
    (mkSram {
      depth = 8;
      width = 8;
    }).component
  ];
}
