{
  description = "Kubernetes lab router";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { nixpkgs, ... }: {
    nixosConfigurations.router = nixpkgs.lib.nixosSystem {
      system = "x86_64-linux";

      modules = [
        {
          networking.hostName = "lab-router";
          system.stateVersion = "26.05";

          boot.kernel.sysctl = {
            "net.ipv4.ip_forward" = 1;
          };

          boot.initrd.kernelModules = [
            "virtio_pci"
            "virtio_blk"
            "virtio_net"
          ];

          boot.kernelParams = [
            "console=tty0"
            "console=ttyS0,115200n8"
          ];

          services.openssh = {
            enable = true;
            openFirewall = false;

            settings = {
              PasswordAuthentication = false;
              KbdInteractiveAuthentication = false;
              PermitRootLogin = "prohibit-password";
            };
          };

          services.haproxy = {
            enable = true;

            config =
              let
                controlPlanes = builtins.fromJSON (builtins.readFile ./control-planes.json);
                servers = nixpkgs.lib.mapAttrsToList (name: ip: "server ${name} ${ip}:6443 check") controlPlanes;
              in
              ''
                listen kubernetes-api
                  bind 0.0.0.0:6443
                  mode tcp
                  balance roundrobin
                  timeout connect 5s
                  timeout client 1h
                  timeout server 1h

                  ${nixpkgs.lib.concatStringsSep "\n  " servers}
              '';
          };

          users.users.root.openssh.authorizedKeys.keyFiles = [
            ./admin.pub
          ];

          systemd.network.enable = true;
          networking.useDHCP = false;

          networking.nat = {
            enable = true;
            externalInterface = "wan";
            internalInterfaces = [
              "lan-a"
              "lan-b"
              "lan-c"
            ];
          };

          networking.firewall = {
            enable = true;

            interfaces = nixpkgs.lib.genAttrs [ "wan" "lan-a" "lan-b" "lan-c" ] (
              name:
              if name == "wan" then
                {
                  allowedTCPPorts = [
                    22
                    6443
                  ];
                }
              else
                {
                  allowedTCPPorts = [
                    53
                    6443
                  ];
                  allowedUDPPorts = [
                    53
                    67
                  ];
                }
            );
          };

          systemd.network.links = {
            "10-wan" = {
              matchConfig.MACAddress = "52:54:00:00:00:01";
              linkConfig.Name = "wan";
            };

            "10-lan-a" = {
              matchConfig.MACAddress = "52:54:00:01:00:01";
              linkConfig.Name = "lan-a";
            };
            "10-lan-b" = {
              matchConfig.MACAddress = "52:54:00:02:00:01";
              linkConfig.Name = "lan-b";
            };
            "10-lan-c" = {
              matchConfig.MACAddress = "52:54:00:03:00:01";
              linkConfig.Name = "lan-c";
            };
          };

          systemd.network.networks = {
            "10-wan" = {
              matchConfig.Name = "wan";
              networkConfig.DHCP = "ipv4";
            };
            "10-lan-a" = {
              matchConfig.Name = "lan-a";
              address = [ "192.168.101.1/24" ];
            };
            "10-lan-b" = {
              matchConfig.Name = "lan-b";
              address = [ "192.168.102.1/24" ];
            };
            "10-lan-c" = {
              matchConfig.Name = "lan-c";
              address = [ "192.168.103.1/24" ];
            };
          };

          services.dnsmasq = {
            enable = true;

            # systemd-resolved is doing this
            resolveLocalQueries = false;

            settings = {
              interface = [
                "lan-a"
                "lan-b"
                "lan-c"
              ];

              # systemd-resolved is listening there
              bind-dynamic = true;
              except-interface = "lo";

              dhcp-host = builtins.fromJSON (builtins.readFile ./dhcp-hosts.json);

              dhcp-range = [
                "192.168.101.100,192.168.101.199,12h"
                "192.168.102.100,192.168.102.199,12h"
                "192.168.103.100,192.168.103.199,12h"
              ];

              no-resolv = true;
              server = [ "192.168.200.1" ];
            };
          };

        }
      ];
    };
  };
}
