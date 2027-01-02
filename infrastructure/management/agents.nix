{ lib, pkgs, ... }:
let
  # Settings, keys and home folders. The deployer keeps this disk.
  agents = "/var/lib/private/agents";

  kubernetesUser = pkgs.writers.writeJSON "kubernetes-user.json" {
    apiVersion = "v1";
    kind = "Config";
    users = [{
      name = "lab";
      user.exec = {
        apiVersion = "client.authentication.k8s.io/v1";
        command = "ssh";
        args = [ "-T" "token@secrets.lab.test" "kubernetes" ];
        interactiveMode = "Never";
      };
    }];
  };

  python = pkgs.python3.withPackages (packages: [ packages.cryptography ]);
in
{
  networking.hostName = "lab-agents";
  systemd.network.networks."10-mgmt".address = [ "192.168.100.13/24" ];

  image.modules.qemu.virtualisation.diskSize = 20 * 1024;

  fileSystems.${agents} = {
    device = "/dev/vdb";
    fsType = "ext4";
    autoFormat = true;
  };

  nixpkgs.config.allowUnfreePredicate = pkg: lib.getName pkg == "claude-code";

  environment.systemPackages = with pkgs; [
    claude-code
    codex
    pi-coding-agent
    curl
    git
    jq
    kubectl
    python3
    ripgrep
    tea
  ];

  # Agents fetch further tools with "nix shell".
  nix = {
    settings.experimental-features = [ "nix-command" "flakes" ];
    gc.automatic = true;
  };

  programs.ssh.extraConfig = ''
    Host *.lab.test
      BatchMode yes
      IdentitiesOnly yes
      IdentityFile ''${CREDENTIALS_DIRECTORY}/key
      StrictHostKeyChecking accept-new
      UserKnownHostsFile /tmp/known_hosts
  '';

  systemd.services."agent@" = {
    description = "AI agent %i";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    path = [ "/run/current-system/sw" ];
    environment = {
      HOME = "%S/agents/%i";
      SHELL = "/run/current-system/sw/bin/bash";
      KUBECONFIG = "/tmp/kubeconfig.json:${kubernetesUser}";
      GIT_AUTHOR_NAME = "%i";
      GIT_AUTHOR_EMAIL = "%i@lab.test";
      GIT_COMMITTER_NAME = "%i";
      GIT_COMMITTER_EMAIL = "%i@lab.test";
      PYTHONUNBUFFERED = "1";
    };
    serviceConfig = {
      Type = "notify";
      NotifyAccess = "all";
      ExecStart = "${python}/bin/python ${./launcher.py} %i";
      Restart = "always";
      RestartSec = 60;
      DynamicUser = true;
      User = "agent-%i";
      StateDirectory = "agents/%i";
      StateDirectoryMode = "0700";
      WorkingDirectory = "%S/agents/%i";
      LoadCredential = [
        "key:${agents}/%i.key"
        "settings:${agents}/%i.json"
      ];
    };
  };

  systemd.services.agents = {
    description = "Start the added agents after a reboot";
    wantedBy = [ "multi-user.target" ];
    unitConfig.ConditionDirectoryNotEmpty = "/var/lib/started-agents";
    serviceConfig.Type = "oneshot";
    script = ''
      for name in $(ls /var/lib/started-agents); do
        systemctl start --no-block "agent@$name"
      done
    '';
  };
}
