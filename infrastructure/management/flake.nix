{
  description = "Management VMs";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { nixpkgs, ... }: {
    nixosConfigurations = nixpkgs.lib.genAttrs [ "git" "identity" ] (name:
      nixpkgs.lib.nixosSystem {
        system = "x86_64-linux";
        modules = [ ./common.nix ./${name}.nix ];
      });
  };
}
