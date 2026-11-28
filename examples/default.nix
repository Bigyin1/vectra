# Component factories and the public build targets of this demo.
{ lib, mkProject }:
let
  mkIncrement = import ./increment { inherit mkProject; };
  mkCounter = import ./counter { inherit mkProject mkIncrement; };
  mkSram = import ./sram { inherit mkProject; };
  increment = mkIncrement { };
  statusRegister = import ./status-register { inherit mkProject increment; };
  mkSoc = import ./soc {
    inherit
      mkProject
      mkCounter
      statusRegister
      mkSram
      ;
  };
  soc = mkSoc { };
  counters = {
    plus-1 = mkCounter { step = 1; };
    plus-3 = mkCounter { step = 3; };
  };
  memories = {
    "4x4" = mkSram {
      depth = 4;
      width = 4;
    };
    "4x8" = mkSram {
      depth = 4;
      width = 8;
    };
    "8x4" = mkSram {
      depth = 8;
      width = 4;
    };
    "8x8" = mkSram {
      depth = 8;
      width = 8;
    };
  };
  prefix = component: lib.mapAttrs' (stage: lib.nameValuePair "${component}-${stage}");
  variants =
    name: designs:
    lib.mergeAttrsList (
      lib.mapAttrsToList (variant: design: prefix "${name}-${variant}" design.packages) designs
    );
in
{
  inherit
    mkIncrement
    mkCounter
    mkSram
    mkSoc
    increment
    statusRegister
    soc
    counters
    memories
    ;
  packages =
    soc.packages
    // prefix "increment" increment.packages
    // prefix "status-register" statusRegister.packages
    // variants "counter" counters
    // variants "sram" memories;
}
