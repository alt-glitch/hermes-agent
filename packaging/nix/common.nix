# What the NixOS and Home Manager modules share: the options that describe a Hermes install and the
# script that writes them into HERMES_HOME before the gateway starts.
{ lib, pkgs, self }:
let
  inherit (lib) mkOption types;
  yaml = pkgs.formats.yaml { };
in
{
  options = {
    package = mkOption {
      type = types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      defaultText = lib.literalExpression "hermes-agent.packages.\${system}.default";
      description = "The hermes-agent package.";
    };
    settings = mkOption {
      type = yaml.type;
      default = { };
      example = lib.literalExpression ''{ model.default = "anthropic/claude-sonnet-4"; terminal.backend = "local"; }'';
      description = ''
        Hermes configuration, deep-merged into config.yaml at every start: these keys win, every
        other key (what `hermes config set` and the apps write) is kept.
      '';
    };
    configFile = mkOption {
      type = types.nullOr types.path;
      default = null;
      description = "An existing config.yaml installed as it is at every start; replaces `settings`.";
    };
    environment = mkOption {
      type = types.attrsOf types.str;
      default = { };
      description = "Environment variables for the gateway (not secrets: they end up in the Nix store).";
    };
    environmentFiles = mkOption {
      # Strings, not paths: a path literal would copy the secret into the world-readable store.
      type = types.listOf types.str;
      default = [ ];
      description = "Files of KEY=value secrets for the gateway. Values are literal and never run as shell commands.";
    };
    documents = mkOption {
      type = types.attrsOf (types.either types.lines types.path);
      default = { };
      example = lib.literalExpression ''{ "SOUL.md" = "You are a concise assistant."; }'';
      description = "Files written into HERMES_HOME at every start (SOUL.md, AGENTS.md, ...).";
    };
    extraArgs = mkOption {
      type = types.listOf types.str;
      default = [ ];
      description = "Extra arguments to `hermes gateway run`.";
    };
    extraPackages = mkOption {
      type = types.listOf types.package;
      default = [ ];
      description = "Packages on the gateway's PATH, for the agent's terminal tool.";
    };
    restart = mkOption { type = types.str; default = "always"; description = "systemd Restart= of the gateway."; };
    restartSec = mkOption { type = types.int; default = 5; description = "systemd RestartSec= of the gateway."; };
  };

  # systemd re-reads EnvironmentFile at ExecStart, after ExecStartPre.
  # Keep the gateway on the same profile even if secrets rotated between them.
  gatewayArgv = cfg: home: managedSystem: [
    "${pkgs.coreutils}/bin/env" "HERMES_HOME=${home}" "HERMES_MANAGED=${managedSystem}"
    (lib.getExe cfg.package) "gateway" "run" "--replace"
  ] ++ cfg.extraArgs;

  # Only public configuration and secret file names enter the Nix store.
  # With an argv after the home, the same preparer starts launchd's gateway.
  prepare = cfg: managedSystem:
    let
      python = cfg.package.venv or self.packages.${pkgs.stdenv.hostPlatform.system}.default.venv;
      plan = pkgs.writeText "hermes-prepare.json" (builtins.toJSON {
        inherit managedSystem;
        inherit (cfg) settings configFile environmentFiles;
        documents = lib.mapAttrs (_: doc:
          if builtins.isPath doc then doc else pkgs.writeText "hermes-document" doc
        ) cfg.documents;
      });
    in
    pkgs.writeShellScript "hermes-prepare" ''
      exec ${python}/bin/python3 -I ${./prepare.py} ${plan} "$@"
    '';
}
