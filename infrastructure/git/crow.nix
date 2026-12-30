{ pkgs, ... }:
let
  version = "v8.1.0";
  caBundle = "/etc/ssl/certs/ca-certificates.crt";
  caMount = "${caBundle}:${caBundle}:ro";

  kaniko = pkgs.dockerTools.buildLayeredImage {
    name = "localhost/kaniko";
    tag = "1";
    extraCommands = ''
      mkdir kaniko
      ln -s ${pkgs.kaniko}/bin/executor kaniko/executor
    '';
  };

  # Crow can bind a secret to a plugin and event. Enforce the ref here as well.
  publish = pkgs.writeShellScript "publish-nginx" ''
    set -eu
    [[ "$CI_PIPELINE_EVENT" == push && "$CI_COMMIT_REF" == refs/heads/master ]] || exit 1
    [[ "$CI_COMMIT_SHA" =~ ^[0-9a-f]{40}$ ]] || exit 1

    crane=${pkgs.go-containerregistry.crane}/bin/crane
    image=git.lab.test/lab-admin/nginx-example
    export HOME=/
    printf '%s' "$PLUGIN_TOKEN" | "$crane" auth login git.lab.test -u lab-admin --password-stdin
    "$crane" push image.tar "$image:$CI_COMMIT_SHA"
    digest=$("$crane" digest "$image:$CI_COMMIT_SHA")
    echo "$image@$digest"
  '';

  publisher = pkgs.dockerTools.buildLayeredImage {
    name = "localhost/nginx-publisher";
    tag = "1";
    config.Entrypoint = [ "${publish}" ];
  };

  crowImage = component: imageDigest: hash:
    pkgs.dockerTools.pullImage {
      imageName = "codefloe.com/crowci/crow-${component}";
      finalImageTag = version;
      inherit imageDigest hash;
    };
in
{
  networking.firewall.allowedTCPPorts = [ 8443 ];

  services.haproxy = {
    enable = true;
    config = ''
      defaults
        mode http
        timeout connect 5s
        timeout client 5m
        timeout server 5m

      listen crow
        bind :8443 ssl crt /var/lib/crow/tls.pem
        http-request set-header X-Forwarded-Proto https
        http-request set-header X-Forwarded-For %[src]
        server crow 127.0.0.1:8000

      # Docker expects a mirror at /v2/. Zot stores Hub images under /v2/docker.io/.
      listen docker-hub
        bind 127.0.0.1:5001
        http-request replace-path ^/v2/(.+)$ /v2/docker.io/\1
        server zot 127.0.0.1:5000
    '';
  };

  virtualisation.docker = {
    enable = true;
    daemon.settings.registry-mirrors = [ "http://127.0.0.1:5001" ];
  };

  virtualisation.oci-containers = {
    backend = "docker";
    containers.crow-server = {
      image = "codefloe.com/crowci/crow-server:${version}";
      imageFile = crowImage "server"
        "sha256:03e9decafe46cffe48c0593d376bad9e2cdd104118d24dee388672b9612d878f"
        "sha256-jdwoNQ9FY+Lkkrc0F0cbomzXDzhVPQvgGO97GYJZDfA=";
      networks = [ "host" ];
      volumes = [ "crow-server:/var/lib/crow" caMount ];
      environmentFiles = [ "/var/lib/crow/server.env" "/var/lib/crow/agent.env" ];
      environment = {
        CROW_HOST = "https://ci.lab.test:8443";
        CROW_SERVER_ADDR = "127.0.0.1:8000";
        CROW_TRUSTED_PROXIES = "127.0.0.1";
        CROW_GRPC_ADDR = "127.0.0.1:9000";
        CROW_DATABASE_DRIVER = "sqlite3";
        CROW_DATABASE_DATASOURCE = "/var/lib/crow/crow.sqlite";
        CROW_FORGEJO = "true";
        CROW_FORGEJO_URL = "https://git.lab.test";
        CROW_ADMIN = "lab-admin";
        CROW_OPEN = "false";
        CROW_PLUGINS_PRIVILEGED = "";
        CROW_DISABLE_VERSION_CHECK = "true";
      };
    };

    containers.crow-agent = {
      image = "codefloe.com/crowci/crow-agent:${version}";
      imageFile = crowImage "agent"
        "sha256:341cb055b5cc6546eea04adab8e23ce4a0c9012474d75a9af5ab0f41296f313b"
        "sha256-wsKZv+fYObU02X9txjAs+puzNfXJCXYgriCTyAmeONs=";
      dependsOn = [ "crow-server" ];
      networks = [ "host" ];
      volumes = [
        "crow-agent:/etc/crow"
        "/var/run/docker.sock:/var/run/docker.sock"
        caMount
      ];
      environmentFiles = [ "/var/lib/crow/agent.env" ];
      environment = {
        CROW_SERVER = "127.0.0.1:9000";
        CROW_HEALTHCHECK_ADDR = "127.0.0.1:3000";
        CROW_BACKEND = "docker";
        CROW_MAX_WORKFLOWS = "1";
        # Pipeline containers receive only the public CA bundle.
        CROW_BACKEND_DOCKER_VOLUMES = caMount;
      };
    };
  };

  # The deployer supplies these files after Forgejo is ready.
  systemd.services.haproxy.unitConfig.ConditionPathExists = "/var/lib/crow/tls.pem";
  systemd.services.docker-crow-server.unitConfig.ConditionPathExists = "/var/lib/crow/server.env";
  systemd.services.docker-crow-agent.unitConfig.ConditionPathExists = "/var/lib/crow/agent.env";
  systemd.services.docker-crow-agent.serviceConfig.ExecStartPre = [
    "${pkgs.docker}/bin/docker load -i ${kaniko}"
    "${pkgs.docker}/bin/docker load -i ${publisher}"
  ];
}
