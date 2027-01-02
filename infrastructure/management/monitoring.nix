{ lib, pkgs, ... }:
let
  tls = "/var/lib/monitoring.pem";
  credential = "/run/credentials/caddy.service/tls.pem";

  secrets = "/var/lib/grafana.env";
  openbao = "https://secrets.lab.test";

  dashboards = pkgs.linkFarm "dashboards" ({
    "logs.json" = logs;
  } // lib.mapAttrs' (name: { id, revision, hash }:
    lib.nameValuePair "${name}.json" (pkgs.fetchurl {
      url = "https://grafana.com/api/dashboards/${id}/revisions/${revision}/download";
      inherit hash;
    })) {
      machines = { id = "1860"; revision = "46"; hash = "sha256-5Y3cXcU11MkB+U2pZIvD49Wue2946Y4YW86LKJlhzqM="; };
      kubernetes = { id = "15757"; revision = "47"; hash = "sha256-Tk+fxEt2K0C3nR7QPgiqzOFaN7X9t2CMgpB2w+VMgQA="; };
      pods = { id = "15760"; revision = "43"; hash = "sha256-ycwiPCN3JwwYg3LZQpwI93d9jyPAR9wg8ak5qiC0Y5U="; };
      postgresql = { id = "20417"; revision = "5"; hash = "sha256-sHDGQOzwfB7WaEjfcs3xlR0+znQ7lcG+s716fIYIfN8="; };
    });

  # Shows one VM or container, or all of them.
  logs = pkgs.writeText "logs.json" (builtins.toJSON {
    uid = "logs";
    title = "Logs";
    time = { from = "now-1h"; to = "now"; };
    templating.list = [
      {
        name = "source";
        type = "query";
        datasource.uid = "loki";
        query = "label_values(instance)";
        refresh = 2;
        includeAll = true;
        allValue = ".+";
      }
      { name = "search"; type = "textbox"; }
    ];
    panels = [{
      type = "logs";
      title = "Logs";
      datasource.uid = "loki";
      gridPos = { x = 0; y = 0; w = 24; h = 30; };
      options = { showTime = true; wrapLogMessage = true; };
      targets = [{ refId = "logs"; expr = ''{instance=~"$source"} |= "$search"''; }];
    }];
  });

  # An alert fires for every series that its query returns.
  alert = uid: { title, query, wait }: {
    inherit uid title;
    for = wait;
    condition = "found";
    noDataState = "OK";
    execErrState = "Error";
    data = [
      {
        refId = "series";
        datasourceUid = "prometheus";
        relativeTimeRange = { from = 600; to = 0; };
        model = { expr = query; instant = true; };
      }
      {
        refId = "found";
        datasourceUid = "__expr__";
        model = { type = "math"; expression = "is_number($series)"; };
      }
    ];
  };
in
{
  networking.hostName = "lab-monitoring";
  systemd.network.networks."10-mgmt".address = [ "192.168.100.12/24" ];

  image.modules.qemu.virtualisation.diskSize = 20 * 1024;

  services.caddy = {
    enable = true;
    environmentFile = "/var/lib/alloy.env";

    extraConfig = ''
      (tls) {
        tls ${credential} ${credential}
      }

      grafana.lab.test {
        import tls
        reverse_proxy 127.0.0.1:3000
      }

      # Only Grafana sends notifications, and it connects to ntfy directly.
      ntfy.lab.test {
        import tls
        @read {
          method GET
          not path */publish */send */trigger
        }
        handle @read {
          reverse_proxy 127.0.0.1:2586
        }
        handle {
          respond 403
        }
      }

      monitoring.lab.test {
        import tls
        @metrics {
          method POST
          path /api/v1/write
          header Authorization "Bearer {$WRITE_TOKEN}"
        }
        @logs {
          method POST
          path /loki/api/v1/push
          header Authorization "Bearer {$WRITE_TOKEN}"
        }
        handle @metrics {
          reverse_proxy 127.0.0.1:9090
        }
        handle @logs {
          reverse_proxy 127.0.0.1:3100
        }
        handle {
          respond 403
        }
      }
    '';
  };

  # The deployer delivers the certificate and secrets, then starts Caddy and Grafana.
  systemd.services.caddy = {
    unitConfig.ConditionPathExists = tls;
    serviceConfig.LoadCredential = "tls.pem:${tls}";
  };
  systemd.services.grafana = {
    unitConfig.ConditionPathExists = secrets;
    serviceConfig.EnvironmentFile = secrets;
  };

  services.prometheus = {
    enable = true;
    listenAddress = "127.0.0.1";
    retentionTime = "14d";
    extraFlags = [ "--web.enable-remote-write-receiver" ];
  };

  services.loki = {
    enable = true;

    configuration = {
      auth_enabled = false;

      server = {
        http_listen_address = "127.0.0.1";
        http_listen_port = 3100;
        grpc_listen_address = "127.0.0.1";
      };

      common = {
        path_prefix = "/var/lib/loki";
        replication_factor = 1;
        instance_addr = "127.0.0.1";
        ring.kvstore.store = "inmemory";
        storage.filesystem = {
          chunks_directory = "/var/lib/loki/chunks";
          rules_directory = "/var/lib/loki/rules";
        };
      };

      schema_config.configs = [{
        from = "2026-01-01";
        store = "tsdb";
        object_store = "filesystem";
        schema = "v13";
        index = { prefix = "index_"; period = "24h"; };
      }];

      limits_config = {
        retention_period = "14d";
        deletion_mode = "disabled";
      };

      compactor = {
        retention_enabled = true;
        delete_request_store = "filesystem";
      };

      analytics.reporting_enabled = false;
    };
  };

  services.ntfy-sh = {
    enable = true;
    settings = {
      base-url = "https://ntfy.lab.test";
      listen-http = "127.0.0.1:2586";
      behind-proxy = true;
      cache-duration = "336h";
    };
  };

  services.grafana = {
    enable = true;

    settings = {
      server = {
        domain = "grafana.lab.test";
        root_url = "https://grafana.lab.test/";
      };

      security = {
        admin_user = "lab-admin";
        admin_password = "$__env{ADMIN_PASSWORD}";
        secret_key = "$__env{SECRET_KEY}";
      };

      auth = {
        # People get one account, whether they use the website or the API.
        oauth_allow_insecure_email_lookup = true;
        login_maximum_lifetime_duration = "12h";
      };

      "auth.generic_oauth" = {
        enabled = true;
        name = "OpenBao";
        client_id = "$__env{OPENBAO_CLIENT_ID}";
        client_secret = "$__env{OPENBAO_CLIENT_SECRET}";
        scopes = "openid profile";
        auth_url = "${openbao}/ui/vault/identity/oidc/provider/lab/authorize";
        token_url = "${openbao}/v1/identity/oidc/provider/lab/token";
        api_url = "${openbao}/v1/identity/oidc/provider/lab/userinfo";
        login_attribute_path = "nickname";
      };

      "auth.jwt" = {
        enabled = true;
        header_name = "X-JWT-Assertion";
        jwk_set_url = "${openbao}/v1/identity/oidc/.well-known/keys";
        expect_claims = builtins.toJSON { iss = "${openbao}/v1/identity/oidc"; aud = "grafana"; };
        username_claim = "username";
        email_claim = "email";
        auto_sign_up = true;
      };

      analytics = {
        reporting_enabled = false;
        check_for_updates = false;
        check_for_plugin_updates = false;
      };
    };

    provision = {
      enable = true;

      datasources.settings.datasources = [
        {
          name = "Prometheus";
          uid = "prometheus";
          type = "prometheus";
          url = "http://127.0.0.1:9090";
          isDefault = true;
          # Alloy collects metrics once a minute.
          jsonData.timeInterval = "1m";
        }
        {
          name = "Loki";
          uid = "loki";
          type = "loki";
          url = "http://127.0.0.1:3100";
        }
      ];

      dashboards.settings.providers = [{ name = "Lab"; options.path = dashboards; }];

      alerting = {
        contactPoints.settings.contactPoints = [{
          name = "ntfy";
          receivers = [{
            uid = "ntfy";
            type = "webhook";
            settings = {
              url = "http://127.0.0.1:2586/alerts?template=grafana";
              title = "{{ .CommonLabels.alertname }}";
              message = ''
                {{ range .Alerts }}{{ .Status }}: {{ join " " (.Labels.Remove (stringSlice "alertname" "grafana_folder")).Values }}
                {{ end }}'';
            };
          }];
        }];

        policies.settings.policies = [{
          receiver = "ntfy";
          group_by = [ "alertname" ];
          group_interval = "1m";
          repeat_interval = "12h";
        }];

        rules.settings.groups = [{
          name = "Lab";
          folder = "Lab";
          interval = "1m";
          rules = lib.mapAttrsToList alert {
            site = {
              title = "Site is down";
              query = "max by (instance) (probe_success) == 0";
              wait = "1m";
            };
            machine = {
              title = "Machine stopped sending data";
              query = "group by (instance) (last_over_time(node_time_seconds[14d])) unless group by (instance) (last_over_time(node_time_seconds[3m]))";
              wait = "1m";
            };
            kubernetes = {
              title = "Kubernetes stopped sending data";
              query = "absent(kube_node_info)";
              wait = "5m";
            };
            disk = {
              title = "Disk is nearly full";
              query = ''
                min by (instance, device) (node_filesystem_avail_bytes{fstype=~"ext4|xfs"} / node_filesystem_size_bytes) < 0.1
                or min by (namespace, persistentvolumeclaim) (kubelet_volume_stats_available_bytes / kubelet_volume_stats_capacity_bytes) < 0.1
              '';
              wait = "10m";
            };
            application = {
              title = "Application is unhealthy";
              query = ''group by (name, health_status) (argocd_app_info{health_status!="Healthy"})'';
              wait = "10m";
            };
            replica = {
              title = "PostgreSQL replica is missing";
              query = "min by (namespace, pod) (cnpg_pg_replication_streaming_replicas < 2 and cnpg_pg_replication_in_recovery == 0)";
              wait = "10m";
            };
            backup = {
              title = "PostgreSQL has no recent backup";
              query = "time() - max by (namespace) (barman_cloud_cloudnative_pg_io_last_available_backup_timestamp) > 26 * 3600";
              wait = "10m";
            };
          };
        }];
      };
    };
  };

  environment.etc."alloy/sites.alloy".text = ''
    prometheus.exporter.blackbox "sites" {
      config = "{ modules: { http: { prober: http, timeout: 5s } } }"
  '' + lib.concatMapStrings (site: ''

      target {
        name    = "${site}"
        address = "https://${site}"
        module  = "http"
      }
  '') [
    "app.lab.test"
    "argocd.lab.test"
    "ci.lab.test:8443"
    "git.lab.test"
    "secrets.lab.test"
  ] + ''
    }

    discovery.relabel "sites" {
      targets = prometheus.exporter.blackbox.sites.targets

      rule {
        source_labels = ["__param_target"]
        target_label  = "instance"
      }
    }

    prometheus.scrape "sites" {
      targets         = discovery.relabel.sites.output
      scrape_interval = "15s"
      forward_to      = [prometheus.remote_write.monitoring.receiver]
    }
  '';
}
