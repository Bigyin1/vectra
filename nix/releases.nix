# A primary package owns one component release. Other results inherit that release.
{ pkgs }:
let
  inherit (pkgs) lib;
  inherit (builtins) unsafeDiscardStringContext;
  inherit (lib) escapeShellArg escapeShellArgs;

  # Each artifact role gets its own Nix output. The default role is named "out" internally.
  makePackage =
    {
      name,
      default,
      files,
      inputs,
      metadata,
      command ? null,
    }:
    let
      outputName = role: if role == default then "out" else role;
      artifactNames = lib.mapAttrs (
        role: filename:
        if
          builtins.any (
            part:
            builtins.elem part [
              ""
              "."
              ".."
            ]
          ) (lib.splitString "/" filename)
          || baseNameOf filename == "release.json"
        then
          throw "${name}: invalid artifact path for ${role}: ${filename}"
        else
          filename
      ) files;
      destinations = lib.mapAttrs (
        role: filename: "${builtins.placeholder (outputName role)}/${filename}"
      ) artifactNames;
      artifactPaths = builtins.attrValues destinations;
      copyInputs = lib.concatMapAttrsStringSep "\n" (
        role: input: "cp -- ${escapeShellArg "${input}"} ${escapeShellArg destinations.${role}}"
      ) inputs;
      receipt = builtins.toFile "release.json" (builtins.toJSON metadata + "\n");
      recordOutputs = lib.concatMapStringsSep "\n" (
        path:
        let
          file = escapeShellArg path;
        in
        ''
          if [[ ! -f ${file} || -L ${file} ]]; then
            printf 'Stage did not produce regular file %s\n' ${file} >&2
            exit 1
          fi
          cp -- ${receipt} ${escapeShellArg "${dirOf path}/release.json"}
        ''
      ) artifactPaths;
      package =
        pkgs.runCommand name
          (
            {
              outputs = [ "out" ] ++ map outputName (lib.remove default (builtins.attrNames files));
            }
            // lib.optionalAttrs (command != null) {
              passAsFile = [ "stagePaths" ];
              stagePaths = builtins.toJSON {
                inherit inputs;
                outputs = destinations;
              };
            }
          )
          ''
            mkdir -p -- ${escapeShellArgs (map dirOf artifactPaths)}
            ${if command == null then copyInputs else ''${command pkgs} "$stagePathsPath"''}
            ${recordOutputs}
          '';
      packages = lib.mapAttrs (role: _: lib.getOutput (outputName role) package) files;
      artifacts = lib.mapAttrs (role: filename: "${packages.${role}}/${filename}") artifactNames;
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
      modules ? null,
    }:
    let
      configuration = {
        top = modules.top or null;
        targets = modules.targets or [ ];
      };
      metadata = {
        inherit
          name
          version
          kind
          revision
          ;
        dependencies = builtins.mapAttrs (_: release: release.identity) dependencies;
      }
      // lib.optionalAttrs (modules != null) {
        rtl = configuration // {
          source = builtins.hashString "sha256" (unsafeDiscardStringContext "${modules.root}");
        };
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
        modules =
          if modules == null then
            null
          else
            configuration
            // {
              inherit name kind;
              inherit (result) identity;
              root = "${modules.root}";
              dependencies = builtins.mapAttrs (_: dep: dep.primary.modules) (
                lib.filterAttrs (_: dep: dep.primary.modules != null) dependencies
              );
            };
      };
    };

  mkStage =
    {
      stage,
      upstream,
      default,
      files,
      inputs,
      command,
    }:
    let
      inputsByStage = builtins.attrValues upstream;
      primary = (builtins.head inputsByStage).primary;
      metadata = {
        inherit stage;
        primary = removeAttrs primary [
          "dependencies"
          "modules"
        ];
        upstream = builtins.mapAttrs (_: release: release.identity) upstream;
      };
      result = makePackage {
        name = "${primary.name}-${stage}-${primary.version}";
        inherit
          default
          files
          inputs
          metadata
          command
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
