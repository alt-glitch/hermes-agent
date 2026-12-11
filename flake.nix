# Hermes Agent as a Nix flake. It lives at the root because `nix run github:NousResearch/hermes-agent`
# and `inputs.hermes-agent.url = "github:NousResearch/hermes-agent"` name the repository root;
# everything it builds is in packaging/nix/.
#
#   nix run github:NousResearch/hermes-agent              the hermes command
#   nix build .#pm-ripgrep                                 any tool pinned in src/pm/lock.json
#   nixosModules.default / homeManagerModules.default      services.hermes-agent (see packaging/nix)
{
  description = "Hermes Agent: the self-improving AI agent by Nous Research";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    pyproject-nix = {
      url = "github:pyproject-nix/pyproject.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    uv2nix = {
      url = "github:pyproject-nix/uv2nix";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.pyproject-nix.follows = "pyproject-nix";
    };
    pyproject-build-systems = {
      url = "github:pyproject-nix/build-system-pkgs";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.pyproject-nix.follows = "pyproject-nix";
      inputs.uv2nix.follows = "uv2nix";
    };
  };

  outputs =
    { self, nixpkgs, ... }@inputs:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "aarch64-darwin" ];
      forEach = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forEach (pkgs: import ./packaging/nix/packages.nix { inherit pkgs inputs; src = self; });
      devShells = forEach (pkgs: {
        default = import ./packaging/nix/shell.nix {
          inherit pkgs;
          hermes = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
        };
      });
      overlays.default = final: _prev: {
        hermes-agent = self.packages.${final.stdenv.hostPlatform.system}.default;
      };
      nixosModules.default = import ./packaging/nix/nixos.nix self;
      homeManagerModules.default = import ./packaging/nix/home-manager.nix self;
    };
}
