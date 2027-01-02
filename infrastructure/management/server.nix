{
  # The servers run without capabilities, so they cannot bind port 443 otherwise.
  boot.kernel.sysctl."net.ipv4.ip_unprivileged_port_start" = 443;

  networking.firewall.allowedTCPPorts = [ 443 ];
  networking.timeServers = [ "192.168.100.1" ];

  systemd.network.networks."10-mgmt" = {
    matchConfig.Driver = "virtio_net";
    gateway = [ "192.168.100.1" ];
    dns = [ "192.168.100.1" ];
  };
}
