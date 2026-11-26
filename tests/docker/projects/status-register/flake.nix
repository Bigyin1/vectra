{
  inputs = {
    flow.url = "git+http://gitlab:18081/root/coreref-flow.git?ref=fixture";
    increment.url = "git+http://gitlab:18081/root/increment.git?ref=fixture";
  };

  outputs =
    {
      self,
      flow,
      increment,
      ...
    }:
    assert flow.lib.requireSameRevision "flow" {
      inherit flow;
      "increment/flow" = increment.inputs.flow;
    };
    flow.lib.mkProject {
      name = "status-register";
      source = self.outPath;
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
      dependencies = system: [ (increment.lib.componentFor system) ];
    };
}
