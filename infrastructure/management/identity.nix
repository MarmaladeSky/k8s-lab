{ lib, pkgs, ... }:
let
  tls = "/var/lib/openbao.pem";
  credential = "/run/credentials/openbao.service/tls.pem";

  accessTokens = "/var/lib/access.env";
  people = "/var/lib/access/repository/people";
  issuer = "/var/lib/access/issuer";
  address = "https://secrets.lab.test";

  issueToken = pkgs.writeShellScript "issue-token" ''
    set -euo pipefail
    export VAULT_ADDR=${address} VAULT_TOKEN=$(< ${issuer})
    read -r _ key < "$SSH_USER_AUTH"
    file=$(${pkgs.gnugrep}/bin/grep -lF "$key" ${people}/*.pub)
    name=$(${pkgs.coreutils}/bin/basename "$file" .pub)
    token=$(${pkgs.openbao}/bin/bao token create -role=people -entity-alias="$name" -field=token)
    export VAULT_TOKEN=$token
    case ''${SSH_ORIGINAL_COMMAND:-} in
      grafana)
        ${pkgs.openbao}/bin/bao read -field=token identity/oidc/token/grafana
        ;;
      kubernetes)
        ${pkgs.openbao}/bin/bao read -format=json identity/oidc/token/kubernetes | ${pkgs.jq}/bin/jq '{
          apiVersion: "client.authentication.k8s.io/v1",
          kind: "ExecCredential",
          status: {
            token: .data.token,
            expirationTimestamp: (now + .data.ttl | todate)
          }
        }'
        ;;
      *)
        echo "$token"
        ;;
    esac
  '';
in
{
  networking.hostName = "lab-identity";
  systemd.network.networks."10-mgmt".address = [ "192.168.100.11/24" ];

  image.modules.qemu.virtualisation.diskSize = 10 * 1024;

  services.openbao = {
    enable = true;

    settings = {
      ui = true;
      api_addr = address;
      cluster_addr = "https://127.0.0.1:8201";
      storage.raft.path = "/var/lib/openbao";

      listener.default = {
        type = "tcp";
        address = "0.0.0.0:443";
        tls_cert_file = credential;
        tls_key_file = credential;
      };

      seal.static = {
        current_key_id = "1";
        current_key = "file:///var/lib/openbao/unseal.key";
      };

      audit = [{
        type = "file";
        path = "journal";
        options.file_path = "stdout";
      }];
    };
  };

  # The deployer delivers the certificate and starts OpenBao.
  systemd.services.openbao = {
    unitConfig.ConditionPathExists = tls;
    serviceConfig.LoadCredential = "tls.pem:${tls}";
    preStart = ''
      key=/var/lib/openbao/unseal.key
      [[ -e $key ]] || head -c 32 /dev/urandom > "$key"
    '';
  };

  nixpkgs.config.allowUnfreePredicate = pkg: lib.getName pkg == "terraform";

  users.groups.token = { };
  users.users.access = {
    isSystemUser = true;
    group = "token";
  };
  users.users.token = {
    isSystemUser = true;
    group = "token";
    useDefaultShell = true;
  };

  systemd.services.access = {
    description = "Apply the access repository";
    startAt = "minutely";
    after = [ "openbao.service" ];
    unitConfig.ConditionPathExists = accessTokens;
    path = [
      pkgs.gitMinimal
      pkgs.openbao
      (pkgs.terraform.withPlugins (plugins: [
        plugins.go-gitea_gitea
        plugins.hashicorp_vault
      ]))
    ];
    environment = {
      GITEA_BASE_URL = "https://git.lab.test";
      VAULT_ADDR = address;
    };
    serviceConfig = {
      Type = "oneshot";
      TimeoutStartSec = "2min";
      User = "access";
      EnvironmentFile = accessTokens;
      WorkingDirectory = "/var/lib/access";
      StateDirectory = "access";
      StateDirectoryMode = "0750";
      UMask = "0027";
    };
    script = ''
      bao token create -orphan -policy=issue-tokens -ttl=5m -field=token > issuer.new
      mv issuer.new ${issuer}

      [[ -d repository ]] || git clone --quiet https://git.lab.test/lab-admin/access.git repository
      git -C repository fetch --quiet
      git -C repository reset --quiet --hard origin/master

      umask 077
      result=0
      for folder in repository/resources/*; do
        state=$STATE_DIRECTORY/$(basename "$folder").tfstate
        terraform -chdir="$folder" init -input=false -no-color -backend-config="path=$state" &&
          terraform -chdir="$folder" apply -input=false -no-color -auto-approve || result=1
      done
      exit $result
    '';
  };

  systemd.timers.access.timerConfig.AccuracySec = "1s";

  # The key alone identifies the person, and a connection only prints a token.
  services.openssh.extraConfig = ''
    Match User token
      AuthorizedKeysFile none
      AuthorizedKeysCommand /etc/ssh/people-keys
      AuthorizedKeysCommandUser token
      ExposeAuthInfo yes
      ForceCommand ${issueToken}
      DisableForwarding yes
      PermitTTY no
      PermitUserRC no
  '';

  # sshd only runs a command whose parent directories are writable by root alone.
  environment.etc."ssh/people-keys" = {
    mode = "0555";
    text = ''
      #!/bin/sh
      exec ${pkgs.gnugrep}/bin/grep -h "" ${people}/*.pub
    '';
  };
}
