# Ordered RTL sources for the requested increment implementation.
{ mkProject }:
{
  step ? 1,
}:
let
  sources = {
    "1" = ./rtl/step_one.v;
    "2" = ./rtl/step_two.v;
    "3" = ./rtl/step_three.v;
  };
in
assert
  builtins.elem step [
    1
    2
    3
  ]
  || throw "increment: step must be 1, 2 or 3";
mkProject {
  name = if step == 1 then "increment" else "increment-by-${if step == 2 then "two" else "three"}";
  source = ./.;
  profile = "rtl";
  parameters = {
    top = "increment";
    verificationDefines = [ "TB_STEP=${toString step}" ];
  };
  rtl = {
    sources = [
      sources.${toString step}
      ./rtl/increment.v
    ];
    testbench = ./rtl/increment_tb.sv;
  };
}
