{ lib, pkgs, ... }:
let
  tls = "/var/lib/openbao.pem";
  credential = "/run/credentials/openbao.service/tls.pem";

  sshPlugin = pkgs.buildGoModule {
    pname = "vault-plugin-auth-ssh";
    version = "0-unstable-2026-12-02";
    src = pkgs.fetchFromGitHub {
      owner = "42wim";
      repo = "vault-plugin-auth-ssh";
      rev = "a0fdaccd447a99608837b2926f1995f98a8d2797";
      hash = "sha256-OyzeSNl9U4QWdFzki/xpizrwx64vXfLKlce2RO4HPZc=";
    };
    vendorHash = "sha256-afV4RE6VTkZ9nIbMiIb674WgHQ+ZuYOXKIjji49NkDQ=";
    subPackages = [ "cmd/vault-plugin-auth-ssh" ];
  };

  accessToken = "/var/lib/access-token";
in
{
  networking.hostName = "lab-identity";
  systemd.network.networks."10-mgmt".address = [ "192.168.100.11/24" ];

  image.modules.qemu.virtualisation.diskSize = 10 * 1024;

  services.openbao = {
    enable = true;

    settings = {
      ui = true;
      api_addr = "https://secrets.lab.test";
      cluster_addr = "https://127.0.0.1:8201";
      plugin_directory = "${sshPlugin}/bin";
      plugin_auto_register = true;
      plugin.auth.${sshPlugin.pname} = {
        command = sshPlugin.pname;
        version = "v0.0.0";
        sha256sum = builtins.hashFile "sha256" "${sshPlugin}/bin/${sshPlugin.pname}";
      };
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

  systemd.services.access = {
    description = "Apply the access repository";
    startAt = "minutely";
    after = [ "openbao.service" ];
    unitConfig.ConditionPathExists = accessToken;
    path = [
      pkgs.gitMinimal
      (pkgs.terraform.withPlugins (plugins: [ plugins.hashicorp_vault ]))
    ];
    environment.VAULT_ADDR = "https://secrets.lab.test";
    serviceConfig = {
      Type = "oneshot";
      DynamicUser = true;
      LoadCredential = "token:${accessToken}";
      RuntimeDirectory = "access";
      WorkingDirectory = "/run/access";
      StateDirectory = "access";
      StateDirectoryMode = "0700";
    };
    script = ''
      export VAULT_TOKEN=$(<"$CREDENTIALS_DIRECTORY/token")
      git clone --quiet --depth 1 https://git.lab.test/lab-admin/access.git .
      for folder in resources/*; do
        state=$STATE_DIRECTORY/$(basename "$folder").tfstate
        terraform -chdir="$folder" init -input=false -no-color -backend-config="path=$state"
        terraform -chdir="$folder" apply -input=false -no-color -auto-approve
      done
    '';
  };
}
