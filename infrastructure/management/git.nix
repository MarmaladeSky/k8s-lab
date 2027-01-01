{ config, lib, pkgs, ... }:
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
      accessControl.repositories."**".anonymousPolicy = [ "read" ];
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
  imports = [ ./crow.nix ];

  networking.hostName = "lab-git";

  image.modules.qemu.virtualisation.diskSize = 20 * 1024;

  networking.firewall.allowedTCPPorts = [ 5000 ];

  systemd.network.networks."10-mgmt".address = [ "192.168.100.10/24" ];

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
      oauth2_client = {
        ENABLE_AUTO_REGISTRATION = true;
        ACCOUNT_LINKING = "auto";
      };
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
}
