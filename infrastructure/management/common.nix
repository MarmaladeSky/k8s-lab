{
  system.stateVersion = "26.05";

  boot.initrd.kernelModules = [
    "virtio_pci"
    "virtio_blk"
    "virtio_net"
  ];

  boot.kernelParams = [
    "console=tty0"
    "console=ttyS0,115200n8"
  ];

  # Forgejo and OpenBao run without capabilities, so they cannot bind port 443 otherwise.
  boot.kernel.sysctl."net.ipv4.ip_unprivileged_port_start" = 443;

  networking.useDHCP = false;
  networking.nftables.enable = true;
  networking.firewall.allowedTCPPorts = [ 443 ];
  networking.timeServers = [ "192.168.100.1" ];

  systemd.network.enable = true;
  systemd.network.networks."10-mgmt" = {
    matchConfig.Driver = "virtio_net";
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

  users.users.root.openssh.authorizedKeys.keyFiles = [ ./admin.pub ];

  security.pki.certificateFiles = [ ./root-ca.crt ];
}
