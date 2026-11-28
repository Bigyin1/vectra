# Select views and compose the routes of a hardware project.
{
  pkgs,
  verilatorPackage,
  mkStage,
}:
{
  name,
  source,
  profile,
  rtl ? { },
  dft ? { },
  backend ? { },
  memory ? { },
  parameters ? { },
  dependencies ? [ ],
  siteTools ? { },
}:
let
  inherit (pkgs) lib;
  stage =
    spec:
    mkStage (
      spec
      // {
        name = "${name}-${spec.name}";
        transform = "coreref.stages.${spec.transform}";
      }
    );
  tool =
    key: packages:
    if siteTools ? ${key} then
      { siteTools = [ siteTools.${key} ]; }
    else
      { nativeBuildInputs = packages; };
  verilator = tool "verilator" [
    verilatorPackage
    pkgs.stdenv.cc
    pkgs.gnumake
  ];
  tcl = tool "tcl" [ pkgs.tcl ];

  components = import ./components.nix {
    inherit lib;
    roots = dependencies;
  };
  inherit (components) macros;
  hasFile = file: file != null && (!builtins.isPath file || builtins.pathExists file);
  dftReady =
    (dft.enabled or false) && profile != "rtl" && profile != "memory" && hasFile (dft.script or null);
  testbench = rtl.testbench or null;
  hasTestbench = hasFile testbench;
  hasBackend = builtins.elem profile [
    "macro"
    "soc"
  ];
  configuration = {
    defines = [ ];
    verificationDefines = [ ];
    macroPlacement = { };
    platform = pkgs.fetchgit {
      name = "orfs-nangate45";
      url = "https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts.git";
      rev = "a9adcf481395d3b1355afda40df1c8bde10a0e40";
      rootDir = "flow/platforms/nangate45";
      fetchSubmodules = false;
      hash = "sha256-zGNtgSAEz96TXxUrmGQxM+7cXoIcihs2K5RT5mJ777U=";
    };
  }
  // parameters;
  rtlArgs = {
    inherit
      lib
      stage
      hasTestbench
      ;
    model = if profile == "macro" then physical.model else null;
    sourceFiles = rtl.sources;
    inherit (components) rtlInputs all synthesizable;
  };
  rtlRoute = import ./rtl.nix (
    rtlArgs
    // {
      inherit configuration verilator testbench;
      inherit (components) abstracts;
    }
  );
  dftRoute = import ./dft.nix (
    rtlArgs
    // {
      inherit tcl;
      inherit (configuration) defines;
      inherit (rtlRoute) simulate;
      inherit (dft) script;
      hierarchical = profile == "dft";
    }
  );
  memoryRoute = import ./memory.nix {
    inherit
      stage
      configuration
      verilator
      ;
    inherit (memory) template testbench;
    inherit (physical) model;
  };
  physical = import ./physical.nix {
    inherit
      lib
      stage
      macros
      configuration
      ;
    inherit (backend) constraints;
    scriptOverrides = backend.scripts or { };
    tools = {
      yosys = tool "yosys" [ pkgs.yosys ];
      openroad = tool "openroad" [ pkgs.openroad ];
    };
    checkSynthesis = profile == "soc";
    rtl =
      if profile == "memory" then
        memoryRoute.source
      else if dftReady then
        dftRoute.artifact
      else
        rtlRoute.forSynth.artifacts.out;
  };
in
assert
  builtins.elem profile [
    "rtl"
    "dft"
    "macro"
    "soc"
    "memory"
  ]
  || throw "unknown route profile '${profile}'";
{
  packages =
    if profile == "memory" then
      memoryRoute.packages // physical.packages
    else
      rtlRoute.packages
      // lib.optionalAttrs dftReady dftRoute.packages
      // lib.optionalAttrs hasBackend physical.packages;
  component = {
    inherit name;
    kind = if profile == "memory" then "macro" else profile;
    id = builtins.toJSON [
      (toString source)
      parameters
    ];
    parameters = configuration;
    views =
      if profile == "memory" then
        memoryRoute.views // physical.views
      else
        {
          rtl = if profile == "macro" then physical.model.artifacts.out else rtl.sources;
        }
        // lib.optionalAttrs (profile == "macro" && rtl ? blackbox) { inherit (rtl) blackbox; }
        // lib.optionalAttrs dftReady dftRoute.views
        // lib.optionalAttrs (profile == "macro") physical.views;
    inherit dependencies;
  };
}
