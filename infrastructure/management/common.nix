{
  imports = [ ./alloy.nix ];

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

  networking.useDHCP = false;
  networking.nftables.enable = true;

  systemd.network.enable = true;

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
