{
  description = "Forgejo VM";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { nixpkgs, ... }: {
    nixosConfigurations.git = nixpkgs.lib.nixosSystem {
      system = "x86_64-linux";

      modules = [
        ({ config, ... }:
        let
          tls = "${config.services.forgejo.stateDir}/tls.pem";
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
          networking.firewall.allowedTCPPorts = [ 443 ];
          networking.timeServers = [ "192.168.100.1" ];

          systemd.network.enable = true;
          systemd.network.networks."10-mgmt" = {
            matchConfig.Type = "ether";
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
              service.DISABLE_REGISTRATION = true;
              session.COOKIE_SECURE = true;
            };
          };

          # The deployer delivers the certificate and starts Forgejo.
          systemd.services.forgejo.unitConfig.ConditionPathExists = tls;

          environment.systemPackages = [ config.services.forgejo.package ];
        })
      ];
    };
  };
}
