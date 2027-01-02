# Local Kubernetes lab

Terraform manages five libvirt networks, a NixOS router, VMs for Forgejo, OpenBao,
monitoring and AI agents, and nine Talos VMs on a single KVM host. Each zone has one control
plane and two workers.

| Network  | Bridge      | Subnet           | Host address  | Router interface | Router address |
| -------- | ----------- | ---------------- | ------------- | ---------------- | -------------- |
| lab-wan  | br-lab-wan  | 192.168.200.0/24 | 192.168.200.1 | wan              | 192.168.200.2  |
| lab-mgmt | br-lab-mgmt | 192.168.100.0/24 | 192.168.100.2 | mgmt             | 192.168.100.1  |
| az-a     | br-az-a     | 192.168.101.0/24 | —             | lan-a            | 192.168.101.1  |
| az-b     | br-az-b     | 192.168.102.0/24 | —             | lan-b            | 192.168.102.1  |
| az-c     | br-az-c     | 192.168.103.0/24 | —             | lan-c            | 192.168.103.1  |

The host provides NAT on `lab-wan` through `192.168.200.1`. The router provides
DHCP, DNS, NTP and outbound NAT for management and the three Kubernetes zones.
It routes traffic between zones and lets them reach management only at Forgejo,
OpenBao and monitoring on port `443` and the image cache on port `5000`. HAProxy
serves the Kubernetes API on port `6443`.

Chrony serves the router's clock without external time servers. DHCP option 42
advertises the router's address on each subnet. Existing guests pick it up at
lease renewal.

## Management network

Libvirt assigns `192.168.100.2/24` to the host bridge `br-lab-mgmt`. The host
connects directly to management VMs, which see `192.168.100.2` as the client.
This traffic bypasses the router, so use host and guest firewalls for access
control.

The NixOS router at `192.168.100.1` provides the default gateway, DHCP and DNS
for management VMs. Use `.10` through `.99` for static assignments. DHCP leases
`.100` through `.199`. Libvirt provides no DHCP, DNS or forwarding on `lab-mgmt`.

The deployer leaves the host resolver unchanged. To resolve lab names in host
applications, forward the `lab.test` zone to `192.168.100.1` in your local resolver.

## Forgejo

Forgejo runs at `192.168.100.10` and serves `https://git.lab.test` inside the lab
with a certificate signed by the lab's root CA. It is also the container registry,
and Kubernetes nodes trust its certificate. Open it from the host in a separate
browser profile. `BROWSER` must be a Chromium-based browser and defaults to
`chromium`.

```bash
BROWSER=google-chrome-stable ./browser.sh
```

Sign in as `lab-admin` with the password in `.secrets/forgejo-admin-password`.
The deployer generates it only when the file is missing.
Use the lab key for Git over SSH.

```bash
export GIT_SSH_COMMAND="ssh -i $PWD/.secrets/k8s-lab -o IdentitiesOnly=yes -o UserKnownHostsFile=$PWD/.secrets/known_hosts"
git clone forgejo@192.168.100.10:lab-admin/nginx-example.git ../nginx-example
```

### Image cache

Zot runs on the same VM and caches images from `docker.io`, `ghcr.io`, `quay.io` and
`registry.k8s.io` for the Kubernetes nodes. If it is down, nodes pull from the
internet. The cache lives in `.cache/images.img` and survives `destroy`. To clear it,
delete the file after `destroy`.

## OpenBao

OpenBao runs on its own VM at `192.168.100.11` and serves `https://secrets.lab.test`.
It unlocks itself with a key created on the VM. Sign in with the `root_token` from
`.secrets/openbao-init.json`. `destroy` deletes this file with the VM.

Deployment creates `lab-admin/access` from [access/](access/). The `access` service on
the VM applies `master` with Terraform every minute. Only `lab-admin` can merge.

- **Add.** Put the public SSH key in `people/<name>.pub` and list the name in
  `groups/developers.yaml`.
- **Remove.** Delete the key and the name. OpenBao then refuses the person and any
  token issued to them, and their Forgejo account is deleted.
- **Change permissions.** Edit the group's policy in `resources/openbao/policies/`.

Sign in with the SSH key. The command prints a token for one hour.

```bash
ssh -T -i <private key> token@192.168.100.11
```

To sign in to Forgejo, Grafana or Argo CD, choose OpenBao on the sign-in page and paste
the token. `lab-admin` uses its password.

The same key works for Git in Forgejo. Everyone can open a pull request in any
repository with a push. Pushing again with the same topic updates it.

```bash
git push origin HEAD:refs/for/master -o topic=my-change -o title='My change'
```

`tea` signs requests to the Forgejo API with the same key, if it is Ed25519 or RSA. Take
`root-ca.crt` from `lab-admin/gitops`.

```bash
export SSL_CERT_FILE=root-ca.crt
tea login add --name lab --url https://192.168.100.10 --ssh-key <private key> \
  --ssh-agent-key "$(ssh-keygen -lf <private key> | cut -d' ' -f2)"
tea pr list --login lab --repo lab-admin/gitops --fields index,title,ci
```

Members of `developers` can read the `nginx` namespace in Kubernetes, except secrets.
Take `kubeconfig.json` from `lab-admin/gitops` and tell `kubectl` to get its
five-minute tokens with the SSH key.

```bash
kubectl config --kubeconfig kubeconfig.json set-credentials lab \
  --exec-api-version client.authentication.k8s.io/v1 --exec-interactive-mode Never \
  --exec-command ssh --exec-arg=-T,-i,<private key>,token@192.168.100.11,kubernetes
kubectl --kubeconfig kubeconfig.json get pods
```

The group's permissions are in [access.yaml](gitops/apps/nginx/access.yaml). It can also read
the state of every application in Argo CD.

```bash
kubectl --kubeconfig kubeconfig.json -n argocd get applications
```

### Tasks

Create an issue in `lab/tasks` and assign it to a person or an agent. Every group in
`access` can write issues there. Forgejo notifies the assignee about assignments, comments,
reviews and merges.

```bash
tea notifications ls --login lab --mine
```

A pull request with `Closes lab/tasks#<number>` in its description closes the task when
it's merged.

## Agents

AI agents work on their own VM, `lab-agents`, at `192.168.100.13`. Each one has its own user,
SSH key, LLM token and private notes. The handbook and roles are in [agents/](agents/).
Manage them from the [development shell](#prerequisites).

```bash
./agent.py add bob developer --harness codex
./agent.py add alice reviewer --harness pi --model anthropic/claude-sonnet-5-6
./agent.py list
./agent.py remove bob
```

`add` asks for the LLM token, or reads it from standard input. Run it again to change the
settings. An empty answer keeps the stored token.

Every minute, a [launcher](infrastructure/management/launcher.py) checks Forgejo for each
agent. It starts a session when the agent is assigned to an issue with news, mentioned with
`@bob` or asked for a review. After three failed sessions, the agent asks `lab-admin` for help.
Grafana has the logs under the unit `agent@bob.service`.

The first `add` creates `lab-admin/agents` from the handbook. Merged changes there apply to
the next session.

Keys, tokens and notes live in `.cache/agents.img` and survive `destroy`. Keep this file
private. After a new deployment, run `add` again for each agent.

### Secrets for applications

External Secrets copies values from OpenBao into Kubernetes secrets every minute. An
application can read only `secret/apps/<its namespace>/` and its passwords for
[data services](#data-services).

1. Store the value in OpenBao under `secret/apps/<namespace>/<name>`.
2. Add a `ServiceAccount` named `secrets` and an `ExternalSecret` to the application in
   `lab-admin/gitops`, as in [secrets.yaml](gitops/apps/nginx/secrets.yaml).

Restart pods that read the secret as an environment variable to use a new value.

## Crow CI

The Forgejo VM (4 vCPUs, 6 GiB RAM) also runs Crow and one Docker agent.
`./browser.sh` opens it at `https://ci.lab.test:8443`. Sign in through
Forgejo as `lab-admin`. Only enable trusted repositories on this shared VM.
The agent runs one workflow at a time.

Deployment creates `lab-admin/nginx-example` from [nginx-example/](nginx-example/).
On pushes and pull requests, [Crow](nginx-example/.crow.yml) checks the HTML and
Nginx response, builds the image with Kaniko and scans it with Trivy. Findings
are informational. Scan errors fail the workflow.

Only pushes to `master` publish the scanned image to
`git.lab.test/lab-admin/nginx-example:<full-commit-sha>` and open a pull request
in `lab-admin/gitops` with its digest. During setup, the deployer pulls the first
image on `lab-git` and checks that it serves `index.html`.

## Argo CD

Deployment creates `lab-admin/gitops` from [gitops/](gitops/). Argo CD watches
`apps/nginx` there and applies changes automatically. A fresh lab runs the public
Nginx image and has one open pull request, which deploys the lab map.

- **Deploy.** Push to `master` in `nginx-example`, then review and merge the pull
  request in `gitops`. Crow uses the `gitops-bot` account, which can't push to
  `master` or merge.
- **Roll back.** Clone `gitops` with the `GIT_SSH_COMMAND` above and revert the
  deployment commit.

```bash
git clone forgejo@192.168.100.10:lab-admin/gitops.git ../gitops
git -C ../gitops revert --no-edit HEAD
git -C ../gitops push
```

`./browser.sh` opens `https://argocd.lab.test` and the Nginx example at
`https://app.lab.test`. Choose OpenBao to sign in for 12 hours. `developers` can view every
application and its logs. Only `admin` can sync, with this password.

```bash
kubectl --kubeconfig .secrets/kubeconfig -n argocd get secret argocd-initial-admin-secret \
  -o jsonpath='{.data.password}' | base64 -d
```

## Publishing an application

The router passes port 443 to the Cilium Gateway on the workers. The Gateway finds the
application by its name.

1. Add an `HTTPRoute` to the application in `lab-admin/gitops`, as in
   [route.yaml](gitops/apps/nginx/route.yaml). The policy there accepts traffic only from
   the Gateway.
2. Add the name to the certificate in [gateway.yaml](platform/gateway/gateway.yaml) and to
   the DNS records in the [router](infrastructure/management/router.nix).

cert-manager signs the certificate with a second CA, which can't sign for Forgejo, Crow CI
or OpenBao.

## Data services

Argo CD runs the services from [data/](gitops/data/) in `lab-admin/gitops`. Each one
recovers on its own when a worker is lost. PostgreSQL can take a few minutes.

| Service       | Address in the cluster                  |
| ------------- | --------------------------------------- |
| PostgreSQL 18 | `pg-blue-rw.postgres.svc:5432`          |
| Valkey        | `valkey-haproxy.valkey.svc:6379`        |
| S3, SeaweedFS | `http://seaweedfs-s3.storage.svc:8333`  |
| OpenSearch 3  | `http://opensearch.opensearch.svc:9200` |

Argo CD doesn't apply changes to them on its own. After merging, press **Sync** on the
application.

To give the application in the `shop` namespace a database, a Valkey user, a bucket and
search indexes:

1. Store a `password` for it in OpenBao under `secret/services/postgres/shop`,
   `secret/services/valkey/shop`, `secret/services/storage/shop` and
   `secret/services/opensearch/shop`.
2. Add it to `values.yaml` of each service in `lab-admin/gitops`, then merge and sync.
   All except S3 refuse connections from any other namespace.

   ```yaml
   # data/postgres and data/opensearch
   applications: [shop]
   # data/valkey, under auth.aclUsers
   shop:
     permissions: "~shop:* &shop:* +@all -@admin -@dangerous"
   # data/storage, under s3.createBuckets
   - name: shop
   ```

3. Read the same passwords in the application with an `ExternalSecret`, as in
   [secrets.yaml](gitops/apps/nginx/secrets.yaml).

The user, database, bucket and S3 access key are all named `shop`. Valkey keys start with
`shop:` and indexes with `shop-`. Only Valkey needs a restart to pick up a changed password.

```bash
kubectl --kubeconfig .secrets/kubeconfig -n valkey rollout restart statefulset/valkey
```

### Restore PostgreSQL

The `postgres` bucket holds a nightly full backup and the WAL, archived every 16 MB or
5 minutes, whichever comes first. Backups are kept for seven days. The bucket is in the
same cluster, so `destroy` deletes them too. Restore to a chosen time in a second cluster.

```bash
kubectl --kubeconfig .secrets/kubeconfig apply -f - <<'EOF'
apiVersion: postgresql.cnpg.io/v1
kind: Cluster
metadata:
  name: pg-restore
  namespace: postgres
spec:
  instances: 1
  imageName: ghcr.io/cloudnative-pg/postgresql:18.7-standard-trixie
  storage:
    size: 2Gi
  bootstrap:
    recovery:
      source: pg-blue
      recoveryTarget:
        targetTime: "2027-01-31 12:00:00+00"
  externalClusters:
    - name: pg-blue
      plugin:
        name: barman-cloud.cloudnative-pg.io
        parameters:
          barmanObjectName: pg-blue
          serverName: pg-blue
EOF
```

If a lost worker comes back during a failover, a PostgreSQL replica can follow the old
primary, and CloudNativePG stops it ([known bug](https://github.com/cloudnative-pg/cloudnative-pg/issues/12286)).
`divergedInstances` names it. Delete its volume and pod to copy it again from the primary.

```bash
kubectl --kubeconfig .secrets/kubeconfig -n postgres get cluster pg-blue -o jsonpath='{.status.divergedInstances}'
kubectl --kubeconfig .secrets/kubeconfig -n postgres delete --wait=false pvc/<replica> pod/<replica>
```

### Restore OpenSearch

OpenSearch saves a snapshot to the `opensearch` bucket every night and keeps it for seven
days. Restore an index next to the original, here as `shop-items-restored`.

```bash
export KUBECONFIG=.secrets/kubeconfig
password=$(kubectl -n opensearch get secret opensearch-admin-password -o jsonpath='{.data.password}' | base64 -d)
kubectl -n opensearch port-forward svc/opensearch 9200 &
curl -u "admin:$password" 'localhost:9200/_cat/snapshots/s3?v'
curl -u "admin:$password" -H 'Content-Type: application/json' \
  'localhost:9200/_snapshot/s3/<snapshot>/_restore' \
  -d '{"indices": "shop-items", "rename_pattern": "(.+)", "rename_replacement": "$1-restored"}'
kill %1
```

## Monitoring

Grafana at `https://grafana.lab.test` keeps metrics and logs for 14 days on its own VM, so
they stay readable while the cluster is down. Choose OpenBao to sign in for 12 hours.
Everyone can read all logs, including those of the VMs, and change nothing. `lab-admin`
uses the password in `.secrets/grafana-admin-password`.

Agents query the same data with their SSH key. Take `root-ca.crt` from `lab-admin/gitops`.

```bash
curl -G --cacert root-ca.crt --resolve grafana.lab.test:443:192.168.100.12 \
  -H "X-JWT-Assertion: $(ssh -T -i <private key> token@192.168.100.11 grafana)" \
  https://grafana.lab.test/api/datasources/proxy/uid/loki/loki/api/v1/query_range \
  --data-urlencode 'query={namespace="nginx"}'
```

Alerts arrive at `https://ntfy.lab.test/alerts`. They and the dashboards are defined in
[monitoring.nix](infrastructure/management/monitoring.nix).

[Alloy](platform/argocd/alloy.yaml) collects the logs of every pod, and metrics from every
container port named `metrics`.

## Prerequisites

Use an x86-64 Linux host with KVM, system libvirt and Nix with flakes enabled.
On NixOS, enable `virtualisation.libvirtd.enable` and add your account to the
`libvirtd` group.

From the repository root, enter the development shell as your regular user.
It provides Python, Terraform, `virsh`, `ip`, `dig`, Git, OpenSSH, OpenSSL, curl,
`step`, jq, `talosctl`, `kubectl`, Helm and K9s. Run the remaining commands inside
the shell.

```bash
nix develop
virsh -c qemu:///system list --all
ip route
```

Check for overlapping subnets before deployment. Keep Terraform state, generated
images, inventory JSON and SSH keys out of Git.

### Storage location

VM disks default to `.storage/` at the repository root. To use another directory,
set `storage_pool_path` to its absolute path in
`infrastructure/terraform/local.auto.tfvars` before deployment.

## Deploy with Python

For a fresh lab, run the following and review Terraform's plan when prompted.

```bash
python3 deploy.py deploy
kubectl --kubeconfig .secrets/kubeconfig get nodes
```

The script checks tools, routes and libvirt before creating anything. It
refuses to overwrite an existing lab. It builds the images of the router and management VMs,
provisions the VMs with Terraform, checks management DNS from the host and starts
Forgejo, Crow CI and OpenBao before installing Talos, Cilium and Argo CD.
Deployment finishes when all nine nodes are ready and prints the URL of the first
deployment pull request.

The script reuses `.secrets/k8s-lab` or generates a passphrase-free SSH key.
It trusts the router's first SSH host key and records it in `.secrets/known_hosts`.

**Destroy deletes all lab disks, including Git repositories.**
To remove the lab or clean up a failed deployment, run the following and type
`destroy` to confirm.

```bash
python3 deploy.py destroy
```

Terraform removes the resources in its local state. If libvirt still reports
lab resources, the script stops and keeps the files for recovery. Otherwise
it preserves the root CA, Forgejo admin password, image cache, agents' home folders and
any SSH keys you supplied.
You can rerun `destroy` after fixing a failure. Both modes accept `--yes` to skip confirmation.

## Manual deployment

Use these steps in Bash as an alternative to `python3 deploy.py deploy`.

### 1. Prepare local files

Generate the lab key and root CA once. If you already have them, reuse them.

```bash
mkdir -p .cache .secrets infrastructure/terraform/images
truncate -s 20G .cache/images.img .cache/agents.img
chmod 700 .secrets
ssh-keygen -t ed25519 -f .secrets/k8s-lab -C k8s-lab
mv .secrets/k8s-lab.pub infrastructure/management/admin.pub
step certificate create "k8s-lab root CA" .secrets/root-ca.crt .secrets/root-ca.key \
  --profile root-ca --not-after 87600h --no-password --insecure
cp .secrets/root-ca.crt infrastructure/management/root-ca.crt
terraform -chdir=infrastructure/terraform init
```

### 2. Export the router inventory

Read the node addresses directly from Terraform.

```bash
echo 'jsonencode(local.router_inventory)' \
  | terraform -chdir=infrastructure/terraform console -no-color \
  | jq -er 'fromjson' > infrastructure/management/inventory.json
```

Expect three reservations, one control plane and two workers per zone.

### 3. Build the images

```bash
cat infrastructure/management/inventory.json
for name in router git identity monitoring agents; do
  nix build path:./infrastructure/management#nixosConfigurations.$name.config.system.build.images.qemu \
    --out-link infrastructure/terraform/images/$name
done
```

### 4. Deploy and verify

Review the plan before approving.

```bash
terraform -chdir=infrastructure/terraform apply
virsh -c qemu:///system net-dhcp-leases lab-wan
ip route get 192.168.100.1
dig -b 192.168.100.2 +short @192.168.100.1 router.lab.test
```

Expect a direct route on `br-lab-mgmt` with source `192.168.100.2`. Once the
router is up, DNS returns its WAN address `192.168.200.2`. Connect over SSH.

```bash
ssh -i .secrets/k8s-lab -o UserKnownHostsFile=.secrets/known_hosts root@192.168.200.2
```

Inside the router, check the five interfaces, default route and services.

```bash
ip -br addr
ip route
systemctl is-active dnsmasq chronyd haproxy
chronyc tracking
systemctl --failed
sysctl net.ipv4.ip_forward
ping -c 3 example.com
```

Expect the addresses above, a default route via `192.168.200.1`, active dnsmasq,
Chrony and HAProxy, no failed units and forwarding set to 1. Client DHCP, DNS and NAT
still need testing from a LAN VM.

Exit SSH. Sign the Forgejo certificate, start Forgejo and create the administrator.

```bash
step certificate create git.lab.test .secrets/git.crt .secrets/git.key \
  --ca .secrets/root-ca.crt --ca-key .secrets/root-ca.key --bundle \
  --san git.lab.test --san 192.168.100.10 --not-after 8760h --no-password --insecure
cat .secrets/git.key .secrets/git.crt \
  | ssh -i .secrets/k8s-lab -o UserKnownHostsFile=.secrets/known_hosts root@192.168.100.10 \
    'umask 077 && cd /var/lib/forgejo && cat > tls.pem && chown forgejo:forgejo tls.pem && systemctl start forgejo'
rm .secrets/git.key .secrets/git.crt
ssh -i .secrets/k8s-lab -o UserKnownHostsFile=.secrets/known_hosts root@192.168.100.10 \
  runuser -u forgejo -- forgejo --work-path /var/lib/forgejo \
  --config /var/lib/forgejo/custom/conf/app.ini admin user create --admin \
  --username lab-admin --email lab-admin@lab.test --random-password
```

Sign in with the printed password and add `infrastructure/management/admin.pub` as an
SSH key in the user settings. Use the current Forgejo password to register
Crow and start its server and agent. Then start OpenBao.

```bash
read -rsp 'Forgejo password: ' password
(umask 077 && printf '%s\n' "$password" > .secrets/forgejo-admin-password)
unset password
python3 -c 'import deploy; deploy.start_crow_server(); deploy.start_crow_agent(); deploy.start_openbao()'
```

### 5. Reach the Talos nodes

Run the remaining commands on the host from the repository root in
Bash.

Export the node inventory and start the SSH tunnel. SSH stays silent after
login. Leave it running through step 7.

```bash
terraform -chdir=infrastructure/terraform output -json node_topology > cluster/talos/topology.json
jq -r '.[].ip | "-L\(sub("^192"; "127")):50000:\(.):50000"' cluster/talos/topology.json \
  | xargs -r ssh -N -i .secrets/k8s-lab -o ExitOnForwardFailure=yes \
    -o UserKnownHostsFile=.secrets/known_hosts root@192.168.200.2
```

In a second terminal at the repository root, run `bash` if you use Fish.
Check the first control plane.

```bash
talosctl get disks --insecure -n 127.168.101.10
```

### 6. Install Talos

Use this step only for a fresh cluster. Check that `/dev/vda` is the 20 GiB
system disk. Installation erases it.
Generate the credentials once and keep `.secrets/` private.

```bash
talosctl gen config k8s-lab https://192.168.200.2:6443 \
  --output .secrets --install-disk /dev/vda \
  --config-patch @cluster/talos/patches/network.yaml \
  --config-patch @cluster/talos/patches/registries.yaml \
  --config-patch "$(jq -Rsc -f cluster/talos/patches/trusted-roots.jq .secrets/root-ca.crt)" \
  --config-patch-worker @cluster/talos/patches/storage.yaml \
  --config-patch-worker @cluster/talos/patches/sysctl.yaml \
  --config-patch-control-plane @cluster/talos/patches/kube-proxy.yaml \
  --config-patch-control-plane @cluster/talos/patches/authentication.yaml \
  --config-patch-control-plane 'machine: {certSANs: [127.168.101.10]}'
```

Create the `access` repository with the cluster's public signing key.

```bash
python3 -c 'import deploy; deploy.setup_access(); deploy.start_monitoring()'
```

Apply the matching configuration and zone labels to each node in maintenance
mode. To resume after the control planes have accepted their configuration,
use `for node in worker-{1..6}; do` as the first line.

```bash
for node in cp-{1..3} worker-{1..6}; do
  role=worker
  [[ $node == cp-* ]] && role=controlplane
  ip=$(jq -er --arg node "$node" '.[$node].ip' cluster/talos/topology.json) || break
  patch=$(jq -c --arg node "$node" -f cluster/talos/patches/topology.jq cluster/talos/topology.json) || break
  talosctl apply-config --insecure -n "127.${ip#*.}" -f ".secrets/$role.yaml" \
    --config-patch "$patch" || break
done
```

### 7. Bootstrap Kubernetes

Wait for the control planes to restart. Bootstrap etcd once on `cp-1` only.

```bash
export TALOSCONFIG="$PWD/.secrets/talosconfig"
talosctl config endpoint 127.168.101.10
talosctl -n 192.168.101.10 get timeservers
talosctl -n 192.168.101.10 bootstrap
```

Wait for the API to start, then save the lab kubeconfig separately.

```bash
talosctl -n 192.168.101.10 kubeconfig .secrets/kubeconfig --merge=false
kubectl --kubeconfig .secrets/kubeconfig get nodes
```

### 8. Install Cilium and open K9s

Stop the SSH tunnel with `Ctrl+C` in the first terminal. The kubeconfig uses
HAProxy on `192.168.200.2:6443` directly.
Nodes can show `NotReady` until Cilium starts.

```bash
kubectl --kubeconfig .secrets/kubeconfig apply --server-side \
  -f https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.6.3/standard-install.yaml
helm upgrade --install cilium cilium --repo https://helm.cilium.io/ --version 1.20.6 \
  --kubeconfig .secrets/kubeconfig -n kube-system -f platform/cilium/values.yaml
kubectl --kubeconfig .secrets/kubeconfig get nodes -L topology.kubernetes.io/zone
```

Expect nine `Ready` nodes, three per zone. Use this command to reconnect.

```bash
k9s --kubeconfig .secrets/kubeconfig
```

### 9. Deploy the applications with Argo CD

Create the `gitops` repository, install Argo CD and the operators, and deploy the public
Nginx image and the data services. The last command creates the bot and `nginx-example`,
then prints the pull request URL.

```bash
python3 -c 'import deploy; deploy.setup_gitops_repository(); deploy.install_argocd(); deploy.install_external_secrets(); deploy.install_data_operators(); deploy.install_gateway(); deploy.store_secrets(); deploy.deploy_applications("alloy", "kube-state-metrics")'
kubectl --kubeconfig .secrets/kubeconfig apply -f platform/argocd/nginx.yaml
python3 -c 'import deploy; deploy.deploy_data_services()'
python3 -c 'import deploy; print(deploy.verify_deployment_pr(*deploy.setup_nginx_example(deploy.setup_gitops_bot())))'
```

## Updating the router

Repeat steps 2 and 3 after inventory changes. For Nix-only changes, run step 3.
Then repeat step 4. A changed image hash triggers replacement of the
router disk and VM. Local changes inside the VM are lost. Verify any changed SSH
host key before trusting it.

If SSH is unavailable, inspect the serial console. Press `Ctrl+]` to detach.

```bash
virsh -c qemu:///system console lab-router
```
