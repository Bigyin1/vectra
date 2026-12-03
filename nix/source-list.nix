{ pkgs }:
let
  python =
    extra:
    pkgs.python3.withPackages (
      ps:
      [
        ps.networkx
        ps.pydantic
        ps.pyyaml
        ps.simpleeval
      ]
      ++ extra ps
    );
  runtime = python (_: [ ]);
  testRuntime = python (ps: [ ps.pytest ]);
in
{
  mkSourceList =
    {
      rtl,
      top ? null,
      targets ? null,
      excludeMacros ? false,
      testbenches ? false,
    }:
    pkgs.runCommand "${rtl.name}-sources.json"
      {
        passAsFile = [ "selection" ];
        selection = builtins.toJSON {
          inherit
            rtl
            top
            targets
            testbenches
            ;
          exclude_macros = excludeMacros;
        };
      }
      ''
        ${runtime}/bin/python3 ${../rtl}/source_list.py "$selectionPath" "$out"
      '';

  check = pkgs.runCommand "modules-yml-tests" { } ''
    export PYTHONPATH=${../rtl}
    export PYTHONDONTWRITEBYTECODE=1
    export MODULES_SCHEMA=${../schemas/modules.schema.json}
    ${testRuntime}/bin/python3 -m pytest -q -p no:cacheprovider ${../tests/modules}
    touch "$out"
  '';
}
