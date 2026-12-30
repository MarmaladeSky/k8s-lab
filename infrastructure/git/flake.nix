{
  description = "Forgejo, Crow CI and image cache VM";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { nixpkgs, ... }: {
    nixosConfigurations.git = nixpkgs.lib.nixosSystem {
      system = "x86_64-linux";

      modules = [
        ./crow.nix
        ({ config, lib, pkgs, ... }:
        let
          tls = "${config.services.forgejo.stateDir}/tls.pem";

          zot = pkgs.fetchurl {
            url = "https://github.com/project-zot/zot/releases/download/v2.1.24/zot-linux-amd64";
            hash = "sha256-49eKXBFj3Hx6+IrxbNc7n61E0lh9DAhRJ8fqbBLCF9A=";
            executable = true;
          };

          zotConfig = pkgs.writers.writeJSON "zot.json" {
            storage.rootDirectory = "/var/lib/zot/images";
            http = {
              address = "0.0.0.0";
              port = "5000";
              compat = [ "docker2s2" ];
            };
            extensions.sync.registries = lib.mapAttrsToList (name: host: {
              urls = [ "https://${host}" ];
              onDemand = true;
              content = [ { prefix = "**"; destination = "/${name}"; } ];
            }) {
              "docker.io" = "registry-1.docker.io";
              "ghcr.io" = "ghcr.io";
              "quay.io" = "quay.io";
              "registry.k8s.io" = "registry.k8s.io";
            };
          };
        in
        {
          networking.hostName = "lab-git";
          system.stateVersion = "26.05";

          image.modules.qemu.virtualisation.diskSize = 20 * 1024;

          boot.initrd.kernelModules = [
            "virtio_pci"
            "virtio_blk"
            "virtio_net"
          ];

          boot.kernelParams = [
            "console=tty0"
            "console=ttyS0,115200n8"
          ];

          # The Forgejo unit drops all capabilities, so it cannot bind port 443 otherwise.
          boot.kernel.sysctl."net.ipv4.ip_unprivileged_port_start" = 443;

          networking.useDHCP = false;
          networking.nftables.enable = true;
          networking.firewall.allowedTCPPorts = [ 443 5000 ];
          networking.timeServers = [ "192.168.100.1" ];

          systemd.network.enable = true;
          systemd.network.networks."10-mgmt" = {
            matchConfig.Driver = "virtio_net";
            address = [ "192.168.100.10/24" ];
            gateway = [ "192.168.100.1" ];
            dns = [ "192.168.100.1" ];
          };

          services.openssh = {
            enable = true;

            settings = {
              PasswordAuthentication = false;
              KbdInteractiveAuthentication = false;
              PermitRootLogin = "prohibit-password";
            };
          };

          users.users.root.openssh.authorizedKeys.keyFiles = [
            ./admin.pub
          ];

          security.pki.certificateFiles = [ ./root-ca.crt ];

          services.forgejo = {
            enable = true;

            settings = {
              server = {
                PROTOCOL = "https";
                DOMAIN = "git.lab.test";
                ROOT_URL = "https://git.lab.test/";
                HTTP_PORT = 443;
                CERT_FILE = tls;
                KEY_FILE = tls;
              };
              "repository.pull-request".DEFAULT_MERGE_STYLE = "squash";
              service.DISABLE_REGISTRATION = true;
              session.COOKIE_SECURE = true;
              webhook.ALLOWED_HOST_LIST = "ci.lab.test";
            };
          };

          # The deployer delivers the certificate and starts Forgejo.
          systemd.services.forgejo.unitConfig.ConditionPathExists = tls;

          environment.systemPackages = [ config.services.forgejo.package ];

          fileSystems."/var/lib/zot" = {
            device = "/dev/vdb";
            fsType = "ext4";
            autoFormat = true;
          };

          # The Zot release binary expects a standard Linux loader.
          programs.nix-ld.enable = true;

          users.users.zot = {
            isSystemUser = true;
            group = "zot";
          };
          users.groups.zot = { };

          systemd.services.zot = {
            description = "Zot image cache";
            wantedBy = [ "multi-user.target" ];
            serviceConfig = {
              ExecStart = "${zot} serve ${zotConfig}";
              User = "zot";
              StateDirectory = "zot";
              Restart = "always";
            };
          };
        })
      ];
    };
  };
}
