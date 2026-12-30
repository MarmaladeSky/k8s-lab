# Self-hosted organization lab

Run the entire organization on the existing KVM host. Developers should be able
to sign in, push code, build an image, deploy a service and restore its data
with the internet disconnected. Keep the services needed to rebuild Kubernetes
on separate VMs within the lab.

The [README](README.md) describes the current deployment. This plan describes
the target architecture. Start with storage capacity, the management network and
a local copy of the software needed to bootstrap the lab.

## Starting point

- [Terraform](infrastructure/terraform/) provisions five libvirt networks, a
  NixOS router and nine Talos VMs. Each of the three simulated zones has one
  control plane and two workers.
- The [router](infrastructure/router/flake.nix) provides DHCP, DNS, NTP, routing
  and NAT. The host reaches SSH at `192.168.200.2:22` and the Kubernetes API through
  HAProxy at `192.168.200.2:6443`.
- [Cilium](platform/cilium/values.yaml) handles pod and Service networking.
  [OpenEBS LVM](platform/openebs/storageclass.yaml) uses each worker's `vg-data`
  volume group. [CloudNativePG](platform/cloudnative-pg/values.yaml) manages
  [pg-blue](platform/postgres/cluster.yaml), with one PostgreSQL instance per
  zone and one synchronous standby acknowledgment per commit.
- The current build still uses public repositories, registries and DNS
  forwarding. The [offline bootstrap](#offline-bootstrap) work covers these
  dependencies.

**Failure boundary.** The lab can simulate a lost worker, zone or Kubernetes
cluster. All VMs share one physical host. A host outage takes the whole lab
offline, including its monitoring.

## Target architecture

```text
KVM host
├── Router SSH and Kubernetes API via lab-wan
│   └── NixOS router · HAProxy · dnsmasq · Chrony
├── Management network · lab-mgmt
│   ├── Git and CI       Forgejo · Crow CI server
│   ├── CI runner        Crow CI agent and isolated builds
│   ├── Artifacts        Harbor · Nexus
│   ├── Identity         Authentik · OpenBao · step-ca
│   ├── Storage          SeaweedFS · backup repositories
│   └── Monitoring       Grafana · VictoriaMetrics · Loki · Alertmanager · Uptime Kuma
└── Talos Kubernetes
    ├── az-a            cp-1 · worker-1 · worker-2
    ├── az-b            cp-2 · worker-3 · worker-4
    ├── az-c            cp-3 · worker-5 · worker-6
    ├── Platform        Cilium · OpenEBS · Argo CD · cert-manager · External Secrets
    ├── Data            CloudNativePG · Valkey · RabbitMQ · OpenSearch
    ├── Applications    Frontend · microservices · background workers
    └── Telemetry       Prometheus · OpenTelemetry Collector · Vector · Hubble
```

Keep management services and their databases independent of `pg-blue`. For
example, Forgejo must still serve the GitOps repository while the workload
cluster is being rebuilt. Keep local recovery accounts for management services
in case single sign-on is unavailable.

## Rollout

Each phase has a check that can be performed entirely inside the lab. The
[technology catalog](#technology-catalog) lists options for later experiments.

- [ ] **1. Foundation.** Make the [lab storage pool](#lab-storage-pool) location
  configurable, verify time synchronization on the nodes and set up the internal
  CA. Check host and node access to management services and preserve SSH and
  Kubernetes API access.
- [ ] **2. Development platform.** Bootstrap Forgejo, Harbor and package mirrors
  from local media. Clone a repository, pull a base image and install build
  dependencies from a clean VM with internet access blocked.
- [ ] **3. CI/CD.** Connect Crow CI to Forgejo, isolate the runner and
  bootstrap Argo CD. Deploy an Nginx example through a Git change and verify
  that reverting the change restores the previous version.
- [ ] **4. Identity and secrets.** Connect Forgejo, Argo CD and Grafana to
  Authentik as they come online. Use OpenBao and External Secrets for workload
  credentials. Test access with a developer account and rotate a test secret.
- [ ] **5. Data protection.** Configure backups and run a PostgreSQL
  point-in-time restore. Before moving existing Helm deployments under Argo CD,
  review ownership and resource differences, starting with manual sync.
- [ ] **6. Application networking.** Add Cilium Gateway API, TLS and network
  policies. Reach `app.lab.test` from the host and verify that the database
  remains private.
- [ ] **7. Observability.** Collect metrics, logs and traces. Verify that a
  failed application probe triggers a local notification and that historical
  data remains accessible during a cluster outage.
- [ ] **8. Application platform.** Add Valkey, RabbitMQ and OpenSearch as the
  example services need them. Follow one request through an API, a background
  job and PostgreSQL.
- [ ] **9. Organization tools.** Add messaging, documentation and project
  tracking. Exercise onboarding and access removal with a test employee.
- [ ] **10. Resilience.** Run the [recovery exercises](#recovery-exercises) and
  record recovery time, lost data and missing offline dependencies.

## Capacity and storage

Check available memory and disk space before provisioning. Allow for growth
of the [VM disks](infrastructure/terraform/storage.tf) and reserve space for
restores. Keep backups on a different physical disk from the primary data.

### Lab storage pool

Use one libvirt directory pool, `k8s-lab`, for the router, Talos nodes and
future management VMs. Keep the existing Terraform resource `libvirt_pool.lab`
and all volume references. The pool location determines which filesystem
provides capacity. Plan Kubernetes rebuilds separately so management VMs and
their disks survive. A full lab destroy still removes all managed disks.

1. Define `storage_pool_path` in `infrastructure/terraform/variables.tf`. Require
   an absolute path and default to the current `/var/lib/libvirt/k8s-lab`.
2. Set the pool's target path in `storage.tf` from that variable. Keep the
   existing `deploy.py` commands and pool checks.
3. Ignore `infrastructure/terraform/local.auto.tfvars` in Git. Document how to
   override `storage_pool_path` in the README. Use a dedicated directory on
   an already mounted filesystem.
4. With the default path, verify that `terraform plan` proposes no storage
   changes. On a fresh deployment with an override, verify that
   `virsh -c qemu:///system pool-dumpxml k8s-lab` shows the chosen path.

Choose the location before deploying. Changing the variable does not move
existing disks. To relocate a disposable lab, destroy it with the original
settings, change the path and redeploy.

### Proposed VM budget

These are target totals, including the existing VMs. The current Talos VMs each
have 2 vCPUs and 2 GiB of RAM. Expand workers incrementally and measure the
effects of concurrent builds, indexing and backups.

| VM or group           |  Count | vCPUs per VM | RAM per VM | Total vCPUs |  Total RAM |
| --------------------- | -----: | -----------: | ---------: | ----------: | ---------: |
| Router                |      1 |            1 |      1 GiB |           1 |      1 GiB |
| Git and CI server     |      1 |            2 |      4 GiB |           2 |      4 GiB |
| CI runner             |      1 |            4 |      8 GiB |           4 |      8 GiB |
| Registry and packages |      1 |            4 |      8 GiB |           4 |      8 GiB |
| Identity and secrets  |      1 |            2 |      4 GiB |           2 |      4 GiB |
| Object storage        |      1 |            4 |      8 GiB |           4 |      8 GiB |
| Monitoring            |      1 |            4 |      8 GiB |           4 |      8 GiB |
| Control planes        |      3 |            2 |      2 GiB |           6 |      6 GiB |
| Workers               |      6 |            4 |      8 GiB |          24 |     48 GiB |
| **Total**             | **16** |              |            |      **51** | **95 GiB** |

## Networking and names

The KVM host connects directly to `lab-mgmt` through `br-lab-mgmt` at
`192.168.100.2/24`. Use host and guest firewalls to control this traffic.
The router at `192.168.100.1` blocks forwarding between management and the
Kubernetes zones. Open specific paths as services need them.

The router serves `lab.test` at `192.168.100.1`. Leave the host resolver
unchanged. Distribute the internal CA certificate to the
host, VMs, Talos nodes, build tools and workloads that need it. Keep the root
signing key offline within the lab.

| Proposed name       | Destination                                                     |
| ------------------- | --------------------------------------------------------------- |
| `router.lab.test`   | NixOS router                                                    |
| `api.lab.test`      | HAProxy on port 6443, once the API certificate covers this name |
| `git.lab.test`      | Forgejo                                                         |
| `ci.lab.test`       | Crow CI                                                         |
| `registry.lab.test` | Harbor                                                          |
| `packages.lab.test` | Nexus                                                           |
| `argocd.lab.test`   | Argo CD                                                         |
| `auth.lab.test`     | Authentik                                                       |
| `secrets.lab.test`  | OpenBao                                                         |
| `grafana.lab.test`  | Grafana                                                         |
| `storage.lab.test`  | SeaweedFS S3 endpoint                                           |
| `status.lab.test`   | Uptime Kuma                                                     |
| `chat.lab.test`     | Mattermost                                                      |
| `wiki.lab.test`     | BookStack                                                       |
| `app.lab.test`      | Example application                                             |

For web applications, route HTTPS from HAProxy to a Cilium Gateway exposed
through a NodePort on the workers. Use an `HTTPRoute` per application. Keep
administration endpoints restricted to authorized lab clients. Applications
reach the PostgreSQL primary at `pg-blue-rw.postgres.svc.cluster.local:5432`.
Developers can use the
[local port forward](README.md#9-deploy-postgresql-with-cloudnativepg) with
individual database credentials.

## Offline bootstrap

Keep a verified copy of the bootstrap tools, infrastructure repository,
management VM images and recovery instructions on local media. The host must be
able to start the router, Git server and registry without any of those services
already running. Keep the initial Terraform state accessible on the host and
back it up before moving any state to a management service.

| Dependency                                                    | Local source                                                          |
| ------------------------------------------------------------- | --------------------------------------------------------------------- |
| Git repositories and CI plugins                               | Forgejo mirrors and pinned local copies                               |
| Terraform CLI and providers                                   | Local binaries, provider filesystem mirror and lock file              |
| Nixpkgs, flake inputs and build dependencies                  | Locally available sources, store closures and binary cache            |
| [Talos installation media](infrastructure/terraform/talos.tf) | Local ISO, installer images and matching administration tools         |
| Kubernetes, Cilium, operators and application images          | Preloaded Harbor projects, including init containers and build images |
| Helm charts and their dependencies                            | Internal OCI registry or packaged charts on disk                      |
| npm, PyPI, Maven and Go modules                               | Preloaded repositories or vendored dependencies                       |
| Public DNS and time services                                  | Internal DNS and a local Chrony time source                           |
| Public certificate issuers                                    | Internal CA and local certificate renewal                             |
| Vulnerability databases                                       | Versioned local snapshots imported with scanner updates               |

Inventory versions and checksums for each import. Include the images used to run
Harbor itself. Replace the public URLs in the build and deployment inputs,
including the [router flake](infrastructure/router/flake.nix) and
[PostgreSQL image](platform/postgres/cluster.yaml). Disable upstream fallbacks,
public DNS forwarding and outbound internet access, including the existing NAT
path through `lab-wan`. Test with empty client caches.

## Delivery workflow

1. Developers push changes to a microservice repository in Forgejo.
2. A Crow CI runner tests the code, builds and scans an image, then pushes it
   to Harbor. The runner has no production kubeconfig.
3. CI proposes an image digest change in the Forgejo GitOps repository.
4. After review, Argo CD reads the desired configuration and applies it to the
   target namespace. Talos nodes pull the image from Harbor.
5. Verify rollout health and exercise a Git revert with the example service.

Separate platform and application permissions with Argo CD projects and
protected Git paths. Restrict changes to the root Application to platform
administrators. Install storage and the CloudNativePG operator before applying
`pg-blue`. Review database and storage changes manually and keep automatic
deletion disabled for these resources.

## Recovery exercises

- [ ] Verify the Barman Cloud Plugin against the local SeaweedFS S3 endpoint.
  Schedule PostgreSQL base backups and continuous WAL archiving. Restore to a
  separate cluster resource at a chosen timestamp and check test records.
- [ ] Save etcd snapshots, Terraform state, Forgejo repositories and database,
  registry data, OpenBao backups and VM configuration. Store encrypted recovery
  material separately from the services it unlocks.
- [ ] Simulate a worker failure and then a zone outage. Verify database
  failover, application reconnection and replica rebuilding on available
  storage. Record how synchronous writes behave when standbys are unavailable.
- [ ] Rebuild a disposable cluster with internet access blocked. Bootstrap
  Talos, Cilium and Argo CD from local copies, restore platform services from
  Git, recover secrets and data, and verify an application transaction.
- [ ] Record elapsed recovery time and the latest recovered transaction. Repeat
  after major changes to storage, networking or the bootstrap process.

## Technology catalog

The first choice in each row is the starting point for that capability. Adopt
tools as a workload needs them. Some products cover several roles. For each
candidate, test local installation, licensing, updates and recovery with
internet access blocked. Alternatives may require different configuration or a
different operator.

### Infrastructure and networking

| Resource                         | Recommended                   | Alternative 1    | Alternative 2                                    |
| -------------------------------- | ----------------------------- | ---------------- | ------------------------------------------------ |
| Virtualization                   | KVM + libvirt                 | Proxmox VE       | XCP-ng                                           |
| Infrastructure as code           | Terraform                     | OpenTofu         | Pulumi with local backend                        |
| Management VM operating system   | NixOS                         | Debian           | Rocky Linux                                      |
| Kubernetes node operating system | Talos                         | Flatcar Linux    | Fedora CoreOS                                    |
| Router and firewall              | NixOS                         | OPNsense         | VyOS                                             |
| DHCP                             | dnsmasq                       | Kea              | systemd-networkd                                 |
| Internal DNS                     | dnsmasq                       | CoreDNS          | BIND 9                                           |
| Load balancer                    | HAProxy                       | Nginx            | Envoy                                            |
| VPN                              | WireGuard                     | OpenVPN          | Headscale with local relay and Tailscale clients |
| Time synchronization             | Chrony                        | NTPsec           | OpenNTPD                                         |
| Terraform state after bootstrap  | PostgreSQL on a management VM | Local filesystem | Local S3-compatible backend                      |

### Source control and delivery

| Resource                     | Recommended               | Alternative 1   | Alternative 2              |
| ---------------------------- | ------------------------- | --------------- | -------------------------- |
| Git hosting                  | Forgejo                   | Gitea           | GitLab CE                  |
| CI pipelines                 | Crow CI                   | Forgejo Actions | Jenkins                    |
| Container registry           | Harbor                    | Zot             | Forgejo Registry           |
| Package repository           | Nexus Repository          | Pulp            | Forgejo Packages           |
| GitOps                       | Argo CD                   | Flux CD         | Fleet                      |
| Kubernetes packaging         | Helm                      | Kustomize       | Carvel                     |
| Deployment strategy          | Argo Rollouts             | Flagger         | Kubernetes rolling updates |
| Code quality                 | SonarQube Community Build | Semgrep CE      | Language-specific linters  |
| Image vulnerability scanning | Trivy                     | Grype           | Clair                      |
| Dependency updates           | Renovate                  | Updatecli       | Dependabot Core            |

### Kubernetes platform

| Resource                | Recommended                       | Alternative 1             | Alternative 2                        |
| ----------------------- | --------------------------------- | ------------------------- | ------------------------------------ |
| Kubernetes installation | Kubernetes on Talos               | RKE2                      | K3s                                  |
| CNI                     | Cilium                            | Calico                    | Antrea                               |
| Service networking      | Cilium eBPF                       | kube-proxy                | Calico eBPF                          |
| Gateway controller      | Cilium Gateway API                | Envoy Gateway             | Traefik                              |
| LoadBalancer services   | Cilium LB IPAM with announcements | MetalLB                   | kube-vip                             |
| Certificate management  | cert-manager                      | ACME clients with step-ca | Manual issuance from the internal CA |
| Persistent storage      | OpenEBS LVM                       | Longhorn                  | Rook-Ceph                            |
| Policy enforcement      | Kyverno                           | OPA Gatekeeper            | ValidatingAdmissionPolicy            |
| Autoscaling             | Horizontal Pod Autoscaler         | KEDA                      | Knative Autoscaling                  |
| Cluster management UI   | Headlamp                          | Rancher                   | Portainer CE                         |
| Terminal management     | K9s                               | kubectl                   | KubeTUI                              |

### Databases and messaging

| Resource                | Recommended     | Alternative 1             | Alternative 2             |
| ----------------------- | --------------- | ------------------------- | ------------------------- |
| PostgreSQL operator     | CloudNativePG   | Zalando Postgres Operator | Crunchy Postgres Operator |
| Connection pooling      | PgBouncer       | Pgpool-II                 | Odyssey                   |
| Cache                   | Valkey          | Redis                     | Dragonfly                 |
| Search                  | OpenSearch      | Elasticsearch             | Meilisearch               |
| Message broker          | RabbitMQ        | NATS JetStream            | Apache ActiveMQ Artemis   |
| Event streaming         | Apache Kafka    | Redpanda                  | Apache Pulsar             |
| Analytics database      | ClickHouse      | Apache Druid              | Apache Pinot              |
| Time-series database    | VictoriaMetrics | InfluxDB                  | TimescaleDB               |
| Database migrations     | Flyway          | Liquibase                 | Atlas                     |
| Database administration | pgAdmin         | Adminer                   | CloudBeaver               |

### Security and identity

| Resource                       | Recommended               | Alternative 1            | Alternative 2                 |
| ------------------------------ | ------------------------- | ------------------------ | ----------------------------- |
| Identity and single sign-on    | Authentik                 | Keycloak                 | Zitadel                       |
| Directory service              | FreeIPA                   | OpenLDAP                 | LLDAP                         |
| Secrets management             | OpenBao                   | HashiCorp Vault          | Infisical                     |
| Kubernetes secrets integration | External Secrets Operator | Secrets Store CSI Driver | SOPS + age                    |
| Internal certificate authority | step-ca                   | OpenBao PKI              | EJBCA Community               |
| Password manager               | Vaultwarden               | Passbolt                 | Self-hosted Bitwarden         |
| Runtime security               | Falco                     | Tetragon                 | KubeArmor                     |
| Artifact signing               | Cosign with local keys    | Notation                 | GPG signatures                |
| Security monitoring            | Wazuh                     | Security Onion           | OpenSearch Security Analytics |

### Observability

| Resource                   | Recommended             | Alternative 1      | Alternative 2           |
| -------------------------- | ----------------------- | ------------------ | ----------------------- |
| Metrics collection         | Prometheus              | VictoriaMetrics    | Grafana Alloy           |
| Dashboards                 | Grafana                 | Perses             | OpenSearch Dashboards   |
| Log storage                | Loki                    | OpenSearch         | VictoriaLogs            |
| Log collection             | Vector                  | Fluent Bit         | Grafana Alloy           |
| Distributed tracing        | Tempo                   | Jaeger             | Zipkin                  |
| Telemetry collection       | OpenTelemetry Collector | Grafana Alloy      | Vector                  |
| Alerting                   | Alertmanager            | Grafana Alerting   | VictoriaMetrics vmalert |
| Uptime monitoring          | Uptime Kuma             | Gatus              | Statping-ng             |
| Network observability      | Cilium Hubble           | Pixie              | NetObserv               |
| Application error tracking | GlitchTip               | Self-hosted Sentry | Bugsink                 |
| Long-term metrics          | VictoriaMetrics         | Thanos             | Grafana Mimir           |

### Storage and backups

| Resource                 | Recommended         | Alternative 1  | Alternative 2      |
| ------------------------ | ------------------- | -------------- | ------------------ |
| S3-compatible storage    | SeaweedFS           | Garage         | Ceph RGW           |
| File sharing             | NFS                 | Samba          | CephFS             |
| Kubernetes backups       | Velero              | K8up           | Kanister           |
| PostgreSQL backups       | Barman Cloud Plugin | pgBackRest     | WAL-G              |
| Filesystem backups       | Restic              | BorgBackup     | Kopia              |
| VM backups               | libvirt backup API  | virtnbdbackup  | Cold QCOW2 backups |
| Secret encryption in Git | SOPS + age          | Sealed Secrets | git-crypt          |

### Organization tools

Keep mail, notifications and conferencing internal. Use local identity, storage,
media relays and notification delivery for these services.

| Resource           | Recommended    | Alternative 1 | Alternative 2          |
| ------------------ | -------------- | ------------- | ---------------------- |
| Messaging          | Mattermost     | Zulip         | Matrix + Element       |
| Documentation      | BookStack      | Wiki.js       | Outline                |
| Project management | Forgejo Issues | OpenProject   | Plane                  |
| Internal email     | Stalwart       | Mailcow       | Postfix + Dovecot      |
| File collaboration | Nextcloud      | Seafile       | ownCloud               |
| Video conferencing | Jitsi Meet     | BigBlueButton | Nextcloud Talk         |
| Developer portal   | Backstage      | Portainer     | Custom service catalog |
| IT inventory       | Snipe-IT       | GLPI          | Ralph                  |
| Network inventory  | NetBox         | Nautobot      | phpIPAM                |
| Notifications      | ntfy           | Gotify        | Apprise                |
| Status page        | Uptime Kuma    | Gatus         | Cachet                 |
