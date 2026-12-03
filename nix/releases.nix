# A primary package owns one component release. Other results inherit that release.
{ pkgs }:
let
  inherit (pkgs) lib;
  inherit (builtins) unsafeDiscardStringContext;

  # Each artifact role gets its own Nix output. The default role is named "out" internally.
  makePackage =
    {
      name,
      default,
      files,
      inputs,
      metadata,
      tool ? null,
    }:
    let
      outputName = role: if role == default then "out" else role;
      outputs = lib.mapAttrs (role: filename: {
        inherit filename;
        output = outputName role;
      }) files;
      package =
        pkgs.runCommand name
          {
            outputs = [ "out" ] ++ map outputName (lib.remove default (builtins.attrNames files));
            passAsFile = [ "PLAN" ];
            PLAN = builtins.toJSON {
              inherit
                inputs
                metadata
                outputs
                tool
                ;
            };
            nativeBuildInputs = [ pkgs.python3 ];
          }
          ''
            python ${./builder.py}
          '';
      packages = lib.mapAttrs (role: _: lib.getOutput (outputName role) package) files;
      artifacts = lib.mapAttrs (role: filename: "${packages.${role}}/${filename}") files;
    in
    if !(builtins.hasAttr default files) || files ? default || files ? out then
      throw "${name}: select a default artifact role and reserve the names default and out"
    else
      {
        inherit artifacts;
        packages = packages // {
          default = packages.${default};
        };
        identity = unsafeDiscardStringContext package.drvPath;
      };

  mkPrimary =
    {
      name,
      version,
      kind,
      revision ? null,
      default,
      files,
      dependencies ? { },
    }:
    let
      metadata = {
        inherit
          name
          version
          kind
          revision
          ;
        dependencies = builtins.mapAttrs (_: release: release.identity) dependencies;
      };
      result = makePackage {
        name = "${name}-${version}";
        inherit default metadata;
        files = builtins.mapAttrs (_: path: unsafeDiscardStringContext (baseNameOf path)) files;
        inputs = files;
      };
    in
    result
    // {
      primary = metadata // {
        inherit (result) identity;
        inherit dependencies;
      };
    };

  mkStage =
    {
      stage,
      upstream,
      default,
      files,
      inputs,
      tool,
    }:
    let
      inputsByStage = builtins.attrValues upstream;
      primary = (builtins.head inputsByStage).primary;
      metadata = {
        inherit stage;
        primary = removeAttrs primary [ "dependencies" ];
        upstream = builtins.mapAttrs (_: release: release.identity) upstream;
      };
      result = makePackage {
        name = "${primary.name}-${stage}-${primary.version}";
        inherit
          default
          files
          inputs
          metadata
          tool
          ;
      };
    in
    if inputsByStage == [ ] then
      throw "${stage}: a stage requires an upstream result"
    else if !(builtins.all (release: release.primary.identity == primary.identity) inputsByStage) then
      throw "${stage}: upstream results have different primary releases"
    else
      result // { inherit primary upstream; };
in
{
  inherit mkPrimary mkStage;
}
