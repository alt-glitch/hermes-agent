# Home Manager: programs.hermes-agent installs the command; services.hermes-agent owns the state
# and, with gateway.enable, runs the gateway as a systemd user service (Linux) or a launchd agent
# (macOS).
self:
{ config, lib, pkgs, ... }:
let
  cfg = config.services.hermes-agent;
  programs = config.programs.hermes-agent;
  common = import ./common.nix { inherit lib pkgs self; };
  inherit (lib) mkOption types;
  managedSystem = "home-manager";
  argv = common.gatewayArgv cfg cfg.hermesHome managedSystem;
  prepare = common.prepare cfg managedSystem;
  environment = { HERMES_HOME = cfg.hermesHome; HERMES_MANAGED = managedSystem; } // cfg.environment;
in
{
  options.programs.hermes-agent = {
    enable = lib.mkEnableOption "the hermes command, with HERMES_HOME exported to your shells";
    package = mkOption {
      type = types.package;
      default = cfg.package;
      defaultText = lib.literalExpression "config.services.hermes-agent.package";
      description = "The hermes-agent package for the command.";
    };
  };

  options.services.hermes-agent = common.options // {
    hermesHome = mkOption {
      type = types.str;
      default = "${config.home.homeDirectory}/.hermes";
      defaultText = lib.literalExpression ''"''${config.home.homeDirectory}/.hermes"'';
      description = "HERMES_HOME for the command and the gateway.";
    };
    gateway.enable = lib.mkEnableOption "the messaging gateway service (Telegram, Discord, Slack, ...)";
  };

  config = lib.mkMerge [
    (lib.mkIf programs.enable {
      home.packages = [ programs.package ];
      home.sessionVariables.HERMES_HOME = cfg.hermesHome;
    })
    (lib.mkIf (cfg.gateway.enable && pkgs.stdenv.hostPlatform.isLinux) {
      systemd.user.services.hermes-agent = {
        Unit = { Description = "Hermes Agent gateway"; After = [ "network-online.target" ]; };
        Service = {
          Environment = lib.mapAttrsToList (name: value: "${name}=${value}") (environment // {
            PATH = "${lib.makeBinPath cfg.extraPackages}:${config.home.profileDirectory}/bin:/run/current-system/sw/bin:/usr/bin:/bin";
          });
          EnvironmentFile = cfg.environmentFiles;
          ExecStartPre = "${prepare} ${lib.escapeShellArg cfg.hermesHome}";
          ExecStart = lib.escapeShellArgs argv;
          Restart = cfg.restart;
          RestartSec = cfg.restartSec;
        };
        Install.WantedBy = [ "default.target" ];
      };
    })
    (lib.mkIf (cfg.gateway.enable && pkgs.stdenv.hostPlatform.isDarwin) {
      # launchd has no EnvironmentFile; the preparer reads assignments before exec.
      launchd.agents.hermes-agent = {
        enable = true;
        config = {
          ProgramArguments = [ (toString prepare) cfg.hermesHome ] ++ argv;
          EnvironmentVariables = environment // { PATH = "${lib.makeBinPath cfg.extraPackages}:/usr/bin:/bin"; };
          KeepAlive = true;
          RunAtLoad = true;
          # launchd opens these before the preparer can create the profile.
          StandardOutPath = "${config.home.homeDirectory}/Library/Logs/hermes-agent.log";
          StandardErrorPath = "${config.home.homeDirectory}/Library/Logs/hermes-agent.err.log";
        };
      };
    })
  ];
}
