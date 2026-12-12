# services.hermes-agent on NixOS: the gateway as a system service under its own user, with
# HERMES_HOME at <stateDir>/.hermes.
#
#   services.hermes-agent = {
#     enable = true;
#     settings.model.default = "anthropic/claude-sonnet-4";
#     environmentFiles = [ config.sops.secrets."hermes/env".path ];
#   };
self:
{ config, lib, pkgs, ... }:
let
  cfg = config.services.hermes-agent;
  common = import ./common.nix { inherit lib pkgs self; };
  inherit (lib) mkOption types;
  home = "${cfg.stateDir}/.hermes";
  managedSystem = "nixos";
in
{
  options.services.hermes-agent = common.options // {
    enable = lib.mkEnableOption "the Hermes Agent gateway";
    user = mkOption { type = types.str; default = "hermes"; description = "The user the gateway runs as."; };
    group = mkOption { type = types.str; default = "hermes"; description = "The group the gateway runs as."; };
    stateDir = mkOption {
      type = types.str;
      default = "/var/lib/hermes";
      description = "The service user's home; HERMES_HOME is its .hermes.";
    };
    workingDirectory = mkOption {
      type = types.str;
      default = "${cfg.stateDir}/workspace";
      defaultText = lib.literalExpression ''"''${stateDir}/workspace"'';
      description = "The gateway's working directory, where the agent's terminal starts.";
    };
    addToSystemPackages = mkOption {
      type = types.bool;
      default = false;
      description = "Put `hermes` on the system PATH and HERMES_HOME in every shell, sharing the gateway's state.";
    };
  };

  config = lib.mkIf cfg.enable {
    users.users = lib.mkIf (cfg.user == "hermes") {
      hermes = { isSystemUser = true; group = cfg.group; home = cfg.stateDir; createHome = true; };
    };
    users.groups = lib.mkIf (cfg.group == "hermes") { hermes = { }; };
    environment.systemPackages = lib.mkIf cfg.addToSystemPackages [ cfg.package ];
    environment.variables = lib.mkIf cfg.addToSystemPackages { HERMES_HOME = home; };
    systemd.tmpfiles.rules = [
      "d ${cfg.stateDir} 0750 ${cfg.user} ${cfg.group} -"
      "d ${cfg.workingDirectory} 0750 ${cfg.user} ${cfg.group} -"
    ];
    systemd.services.hermes-agent = {
      description = "Hermes Agent gateway";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      path = cfg.extraPackages;
      environment = { HERMES_HOME = home; HERMES_MANAGED = managedSystem; HOME = cfg.stateDir; } // cfg.environment;
      serviceConfig = {
        User = cfg.user;
        Group = cfg.group;
        WorkingDirectory = cfg.workingDirectory;
        EnvironmentFile = cfg.environmentFiles;
        ExecStartPre = "${common.prepare cfg managedSystem} ${lib.escapeShellArg home}";
        ExecStart = lib.escapeShellArgs (common.gatewayArgv cfg home managedSystem);
        Restart = cfg.restart;
        RestartSec = cfg.restartSec;
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectSystem = "strict";
        ReadWritePaths = [ cfg.stateDir cfg.workingDirectory ];
      };
    };
  };
}
