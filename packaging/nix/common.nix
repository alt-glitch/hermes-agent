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
      description = "Files of KEY=value secrets for the gateway, e.g. from sops-nix or agenix.";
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

  gatewayArgv = cfg: [ (lib.getExe cfg.package) "gateway" "run" "--replace" ] ++ cfg.extraArgs;

  # $1 is HERMES_HOME. config.yaml is replaced by a rename, so a reader never sees half of it.
  prepare = cfg: pkgs.writeShellScript "hermes-prepare" ''
    set -eu
    home=$1
    mkdir -p "$home"
    ${
      if cfg.configFile != null then ''
        install -m 0640 ${cfg.configFile} "$home/config.yaml.tmp"
        mv "$home/config.yaml.tmp" "$home/config.yaml"
      '' else lib.optionalString (cfg.settings != { }) ''
        new=${yaml.generate "hermes-settings.yaml" cfg.settings}
        if [ -f "$home/config.yaml" ]; then
          ${lib.getExe pkgs.yq-go} eval-all '. as $item ireduce ({}; . * $item)' "$home/config.yaml" "$new" > "$home/config.yaml.tmp"
        else
          cp "$new" "$home/config.yaml.tmp"
        fi
        chmod 0640 "$home/config.yaml.tmp"
        mv "$home/config.yaml.tmp" "$home/config.yaml"
      ''
    }
    ${lib.concatStrings (lib.mapAttrsToList (name: doc: ''
      install -m 0640 ${if builtins.isPath doc then doc else pkgs.writeText name doc} "$home"/${lib.escapeShellArg name}
    '') cfg.documents)}
  '';
}
