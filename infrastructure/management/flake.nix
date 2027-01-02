{
  description = "Router and management VMs";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { nixpkgs, ... }:
    let
      machine = modules: nixpkgs.lib.nixosSystem {
        system = "x86_64-linux";
        modules = [ ./common.nix ] ++ modules;
      };
    in
    {
      nixosConfigurations = {
        router = machine [ ./router.nix ];
        git = machine [ ./server.nix ./git.nix ];
        identity = machine [ ./server.nix ./identity.nix ];
        monitoring = machine [ ./server.nix ./monitoring.nix ];
        agents = machine [ ./server.nix ./agents.nix ];
      };
    };
}
