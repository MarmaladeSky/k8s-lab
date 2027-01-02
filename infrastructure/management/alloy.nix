{
  services.alloy = {
    enable = true;
    environmentFile = "/var/lib/alloy.env";
    extraFlags = [ "--disable-reporting" ];
  };

  # The deployer delivers the token and starts Alloy.
  systemd.services.alloy.unitConfig.ConditionPathExists = "/var/lib/alloy.env";

  environment.etc."alloy/config.alloy".text = ''
    prometheus.exporter.unix "machine" { }

    prometheus.scrape "machine" {
      targets    = prometheus.exporter.unix.machine.targets
      forward_to = [prometheus.remote_write.monitoring.receiver]
    }

    prometheus.remote_write "monitoring" {
      endpoint {
        url          = "https://monitoring.lab.test/api/v1/write"
        bearer_token = sys.env("WRITE_TOKEN")
      }
    }

    loki.relabel "journal" {
      forward_to = []

      rule {
        source_labels = ["__journal__systemd_unit"]
        target_label  = "unit"
      }
    }

    loki.source.journal "machine" {
      labels        = { instance = constants.hostname }
      relabel_rules = loki.relabel.journal.rules
      forward_to    = [loki.write.monitoring.receiver]
    }

    loki.write "monitoring" {
      endpoint {
        url          = "https://monitoring.lab.test/loki/api/v1/push"
        bearer_token = sys.env("WRITE_TOKEN")
      }
    }
  '';
}
