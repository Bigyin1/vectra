# A soft IP component that exports its hierarchical DFT representation.
{ mkProject, increment }:
mkProject {
  name = "status-register";
  source = ./.;
  profile = "dft";
  parameters.top = "status_register";
  rtl = {
    sources = [ ./rtl/rtl.v ];
    testbench = ./rtl/testbench.sv;
  };
  dft = {
    enabled = true;
    script = ./dft/run.tcl;
  };
  dependencies = [ increment.component ];
}
