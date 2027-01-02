{
  description = "Kubernetes lab router";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { nixpkgs, ... }: let
    inventory = builtins.fromJSON (builtins.readFile ./inventory.json);
  in {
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

          services.chrony = {
            enable = true;
            servers = [ ];
            enableRTCTrimming = false;

            # Use the router's clock as the lab reference, even without internet.
            # This /22 covers management and all three Kubernetes zones.
            extraConfig = ''
              local stratum 10
              allow 192.168.100.0/22
            '';
          };

          services.haproxy = {
            enable = true;

            config =
              let
                servers = port: nodes: nixpkgs.lib.concatStringsSep "\n  " (
                  nixpkgs.lib.mapAttrsToList (name: ip: "server ${name} ${ip}:${port} check") nodes
                );
              in
              ''
                defaults
                  mode tcp
                  balance roundrobin
                  timeout connect 5s
                  timeout client 1h
                  timeout server 1h

                listen kubernetes-api
                  bind 0.0.0.0:6443
                  ${servers "6443" inventory.control_planes}

                listen gateway
                  bind 0.0.0.0:443
                  ${servers "8443" inventory.workers}
              '';
          };

          users.users.root.openssh.authorizedKeys.keyFiles = [
            ./admin.pub
          ];

          systemd.network.enable = true;
          networking.useDHCP = false;
          networking.nftables.enable = true;

          networking.nat = {
            enable = true;
            externalInterface = "wan";
            internalInterfaces = [
              "mgmt"
              "lan-a"
              "lan-b"
              "lan-c"
            ];
          };

          networking.firewall = {
            enable = true;
            filterForward = true;

            interfaces = {
              wan.allowedTCPPorts = [ 22 443 6443 ];
            } // nixpkgs.lib.genAttrs [ "mgmt" "lan-a" "lan-b" "lan-c" ] (name: {
              allowedTCPPorts = [ 53 ] ++ nixpkgs.lib.optional (name != "mgmt") 6443;
              allowedUDPPorts = [ 53 67 123 ];
            });

            # NAT allows outbound traffic. Kubernetes zones route to each other, Forgejo, the image cache and OpenBao.
            extraForwardRules = ''
              iifname "lan-*" oifname "lan-*" accept
              iifname "lan-*" oifname "mgmt" ip daddr 192.168.100.10 tcp dport { 443, 5000 } accept
              iifname "lan-*" oifname "mgmt" ip daddr 192.168.100.11 tcp dport 443 accept
            '';
          };

          systemd.network.links = {
            "10-wan" = {
              matchConfig.MACAddress = "52:54:00:00:00:01";
              linkConfig.Name = "wan";
            };

            "10-mgmt" = {
              matchConfig.MACAddress = "52:54:00:04:00:01";
              linkConfig.Name = "mgmt";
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
            "10-mgmt" = {
              matchConfig.Name = "mgmt";
              address = [ "192.168.100.1/24" ];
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
                "mgmt"
                "lan-a"
                "lan-b"
                "lan-c"
              ];

              # systemd-resolved is listening there
              bind-dynamic = true;
              except-interface = "lo";

              # Keep lab.test local and leave Talos DHCP hostnames unchanged.
              domain = "lab.test,192.168.100.0/24,local";
              host-record = [
                "router.lab.test,app.lab.test,argocd.lab.test,192.168.200.2"
                "git.lab.test,192.168.100.10"
                "ci.lab.test,192.168.100.10"
                "secrets.lab.test,192.168.100.11"
              ];

              dhcp-host = inventory.dhcp_hosts;

              # DHCP option 42 uses the router address on the client's subnet.
              dhcp-option = [ "option:ntp-server,0.0.0.0" ];

              dhcp-range = [
                "192.168.100.100,192.168.100.199,12h"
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
