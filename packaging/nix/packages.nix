# The hermes-agent package: uv.lock built by uv2nix on nixpkgs' Python, wrapped with the pm tools
# from src/pm/lock.json on PATH. The Nix store is read-only, so lazy installs are off.
{ pkgs, inputs, src }:
let
  inherit (pkgs) lib;
  tools = import ./pm-tools.nix { inherit pkgs; lockFile = src + "/src/pm/lock.json"; };
  workspace = inputs.uv2nix.lib.workspace.loadWorkspace { workspaceRoot = src; };
  pythonSet = (pkgs.callPackage inputs.pyproject-nix.build.packages { python = pkgs.python314; }).overrideScope (
    lib.composeManyExtensions [
      inputs.pyproject-build-systems.overlays.default
      (workspace.mkPyprojectOverlay { sourcePreference = "wheel"; })
    ]
  );
  venv = pythonSet.mkVirtualEnv "hermes-agent-env" workspace.deps.default;
  onPath = lib.attrValues (lib.getAttrs (lib.filter (name: tools ? ${name}) [ "ripgrep" "ffmpeg" "node" "uv" ]) tools);
  hermes = pkgs.runCommand "hermes-agent-${pythonSet.hermes-agent.version}" {
    nativeBuildInputs = [ pkgs.makeWrapper ];
    meta = { mainProgram = "hermes"; description = "The self-improving AI agent by Nous Research"; license = lib.licenses.mit; };
    passthru = { inherit venv tools; };
  } ''
    makeWrapper ${venv}/bin/hermes $out/bin/hermes \
      --suffix PATH : ${lib.makeBinPath (onPath ++ [ pkgs.git ])} \
      --set HERMES_DISABLE_LAZY_INSTALLS 1 \
      --set-default SSL_CERT_FILE ${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt
  '';
in
{ default = hermes; hermes-agent = hermes; }
// lib.mapAttrs' (name: drv: lib.nameValuePair "pm-${name}" drv) tools
