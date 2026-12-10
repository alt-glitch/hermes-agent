# src/pm/lock.json as Nix data: one derivation per tool with an archive for this system, from the
# same url and sha256 pm verifies. Nothing here names a version or a hash.
{ pkgs, lockFile }:
let
  inherit (pkgs) lib stdenv;
  lock = builtins.fromJSON (builtins.readFile lockFile);
  host = stdenv.hostPlatform;
  target = (if host.isDarwin then "darwin" else "linux") + (if host.isAarch64 then "-arm64" else "-x64");
  isArchive = artifact: lib.any (suffix: lib.hasSuffix suffix artifact.url) [ ".tar.gz" ".tgz" ".tar.xz" ".zip" ];
  artifactsOf = pin: lib.filter isArchive (lib.toList (pin.artifacts.${target} or pin.artifacts.any or [ ]));
  tool = name: pin: stdenv.mkDerivation {
    pname = "pm-${name}";
    inherit (pin) version;
    srcs = map (artifact: pkgs.fetchurl { inherit (artifact) url sha256; }) (artifactsOf pin);
    sourceRoot = ".";
    nativeBuildInputs = [ pkgs.unzip ] ++ lib.optional host.isLinux pkgs.autoPatchelfHook;
    buildInputs = lib.optionals host.isLinux [ stdenv.cc.cc.lib pkgs.zlib ];
    # Libraries a tool loads only for features Hermes does not use (GPU, X) are not required.
    autoPatchelfIgnoreMissingDeps = true;
    dontConfigure = true;
    dontBuild = true;
    # The executables of a bin/ directory when the archive has one, else those at its top.
    installPhase = ''
      rm -f env-vars
      mkdir -p $out/bin $out/lib/${name}
      cp -r . $out/lib/${name}
      cd $out/lib/${name}
      bins=$(find . -maxdepth 3 -type d -name bin)
      if [ -n "$bins" ]; then
        for dir in $bins; do
          for file in "$dir"/*; do
            if [ -x "$file" ]; then ln -sf "$PWD/''${file#./}" $out/bin/; fi
          done
        done
      else
        find . -maxdepth 2 -type f -perm -u+x | while read -r file; do ln -sf "$PWD/''${file#./}" $out/bin/; done
      fi
    '';
    meta.platforms = [ host.system ];
  };
in
lib.mapAttrs tool (lib.filterAttrs (_: pin: artifactsOf pin != [ ]) lock.packages)
