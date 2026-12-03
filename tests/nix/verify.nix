{
  netlist,
  gds,
  vectors,
  dft,
}:
let
  read = directory: filename: builtins.fromJSON (builtins.readFile "${directory}/${filename}");
  primary = (read netlist "release.json").primary;
  routeReceipt = read gds "release.json";
  synthInputs = (read netlist "netlist.v").inputs;
  routeInputs = (read gds "soc.gds").inputs;
  vectorInputs = (read vectors "vectors.json").inputs;
  dftResult = read dft "dft.sv";
in
assert primary.name == "demo.soc";
assert primary.version == "1.0";
assert primary.revision != null;
assert routeReceipt.primary == primary;
assert (read vectors "release.json").primary == primary;
assert
  builtins.attrNames routeReceipt.upstream == [
    "scan"
    "synthesis"
  ];
assert
  dftResult.sources == [
    "util.sv"
    "sram_256x32.sv"
    "sram_512x64.sv"
    "soc.sv"
  ];
assert dftResult.defines == [ "SOC_DFT" ];
assert synthInputs.rtl.file == "dft.sv";
assert synthInputs.scripts.file == "common.tcl";
assert synthInputs.smallLiberty.file == "sram-256x32.lib";
assert synthInputs.largeLiberty.file == "sram-512x64.lib";
assert routeInputs.scanTcl.file == "scan.tcl";
assert routeInputs.technologyGds.file == "techlib.gds";
assert vectorInputs.netlist.file == "routed.v";
assert vectorInputs.atpg.file == "atpg.json";
true
