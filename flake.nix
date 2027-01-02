{
  description = "Development shell for the local Kubernetes lab";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { nixpkgs, ... }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs {
        inherit system;
        config.allowUnfreePredicate = pkg: nixpkgs.lib.getName pkg == "terraform";
      };
    in
    {
      devShells.${system}.default = pkgs.mkShellNoCC {
        packages = with pkgs; [
          (python3.withPackages (python: [ python.cryptography python.pyyaml ]))
          nix
          terraform
          libvirt
          iproute2
          dig
          git
          openssh
          openssl
          curl
          step-cli
          jq
          talosctl
          kubectl
          kubernetes-helm
          k9s
          tea
        ];
      };
    };
}
