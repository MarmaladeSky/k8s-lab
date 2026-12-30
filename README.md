# Local Kubernetes lab

Terraform manages four libvirt networks, a NixOS router and nine Talos VMs on a
single KVM host. Each zone has one control plane and two workers.

| Network | Subnet           | Router address |
| ------- | ---------------- | -------------- |
| lab-wan | 192.168.200.0/24 | 192.168.200.2  |
| az-a    | 192.168.101.0/24 | 192.168.101.1  |
| az-b    | 192.168.102.0/24 | 192.168.102.1  |
| az-c    | 192.168.103.0/24 | 192.168.103.1  |

The host provides NAT on `lab-wan` through `192.168.200.1`. The router provides
DHCP, DNS, inter-zone routing and outbound NAT for the three isolated LANs.

HAProxy forwards Kubernetes API traffic to the control planes on port `6443`.

## Prerequisites

Run the commands from the repository root. Use a Linux host with KVM, system
libvirt, Nix with flakes enabled, Terraform, jq and OpenSSH. On NixOS, enable
`virtualisation.libvirtd.enable` and add your account to the `libvirtd` group.
Verify access as your regular user.

```bash
virsh -c qemu:///system list --all
ip route
```

Check for overlapping subnets before deployment. Keep Terraform state, generated
images, inventory JSON and SSH keys out of Git.

## First deployment

### 1. Prepare local files

Generate the lab key once. If you already have the key pair, reuse it.

```bash
mkdir -p .secrets infrastructure/terraform/images
chmod 700 .secrets
ssh-keygen -t ed25519 -f .secrets/k8s-lab -C k8s-lab
mv .secrets/k8s-lab.pub infrastructure/router/admin.pub
terraform -chdir=infrastructure/terraform init
```

### 2. Build a temporary image

Terraform needs a QCOW2 file to evaluate the router disk configuration. Nix
needs the DHCP and control plane inventory that Terraform calculates. On a fresh
clone, use empty inventories for the first build only. Skip this step if the
image and inventories already exist.

```bash
printf '[]\n' > infrastructure/router/dhcp-hosts.json
printf '{}\n' > infrastructure/router/control-planes.json
nix build path:./infrastructure/router#nixosConfigurations.router.config.system.build.images.qemu \
  --out-link infrastructure/terraform/images/router
```

### 3. Export reservations and build the final image

Read the calculated reservations from a temporary Terraform plan. This avoids
deploying the temporary image. The plan can contain sensitive data. Delete it
after exporting and never apply it.

```bash
terraform -chdir=infrastructure/terraform plan -out=../../.secrets/inventory.tfplan
terraform -chdir=infrastructure/terraform show -json ../../.secrets/inventory.tfplan \
  | jq -e '.planned_values.outputs.dhcp_hosts.value | select(type == "array" and length == 9)' \
  > .secrets/dhcp-hosts.json && mv .secrets/dhcp-hosts.json infrastructure/router/dhcp-hosts.json
terraform -chdir=infrastructure/terraform show -json ../../.secrets/inventory.tfplan \
  | jq -e '.planned_values.outputs.control_planes.value | select(type == "object" and length == 3)' \
  > .secrets/control-planes.json && mv .secrets/control-planes.json infrastructure/router/control-planes.json
rm .secrets/inventory.tfplan
```

Stop if either export fails. Check for three reservations and one control plane
per zone, then rebuild.

```bash
cat infrastructure/router/dhcp-hosts.json infrastructure/router/control-planes.json
nix build path:./infrastructure/router#nixosConfigurations.router.config.system.build.images.qemu \
  --out-link infrastructure/terraform/images/router
```

### 4. Deploy and verify

Review the plan before approving.

```bash
terraform -chdir=infrastructure/terraform apply
virsh -c qemu:///system net-dhcp-leases lab-wan
ssh -i .secrets/k8s-lab -o UserKnownHostsFile=.secrets/known_hosts root@192.168.200.2
```

Inside the router, check the four interfaces, default route and services.

```bash
ip -br addr
ip route
systemctl is-active dnsmasq haproxy
systemctl --failed
sysctl net.ipv4.ip_forward
ping -c 3 example.com
```

Expect the addresses above, a default route via `192.168.200.1`, active dnsmasq
and HAProxy, no failed units and forwarding set to 1. Client DHCP, DNS and NAT
still need testing from a LAN VM.

### 5. Reach the Talos nodes

Exit SSH. Run the remaining commands on the host from the repository root in
Bash. Install `talosctl`, `kubectl`, Helm and K9s.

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
system disk. Installation erases it. Workers use `/dev/vdb` for LVM.
Generate the credentials once and keep `.secrets/` private.

```bash
talosctl gen config k8s-lab https://192.168.200.2:6443 \
  --output .secrets --install-disk /dev/vda \
  --config-patch @cluster/talos/patches/network.yaml \
  --config-patch-control-plane @cluster/talos/patches/kube-proxy.yaml \
  --config-patch-control-plane 'machine: {certSANs: [127.168.101.10]}' \
  --config-patch-worker @cluster/talos/patches/lvm.yaml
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
helm upgrade --install cilium cilium --repo https://helm.cilium.io/ \
  --kubeconfig .secrets/kubeconfig -n kube-system -f platform/cilium/values.yaml
kubectl --kubeconfig .secrets/kubeconfig get nodes -L topology.kubernetes.io/zone
```

Expect nine `Ready` nodes, three per zone. Use this command to reconnect.

```bash
k9s --kubeconfig .secrets/kubeconfig
```

### 9. Deploy PostgreSQL with CloudNativePG

Install OpenEBS LVM and CloudNativePG, then create `pg-blue`.

```bash
kubectl --kubeconfig .secrets/kubeconfig apply -f platform/openebs/namespace.yaml
helm upgrade --install lvm-localpv lvm-localpv --repo https://openebs.github.io/lvm-localpv/ \
  --version 1.10.1 --kubeconfig .secrets/kubeconfig -n openebs \
  -f platform/openebs/values.yaml --wait
kubectl --kubeconfig .secrets/kubeconfig apply -f platform/openebs/storageclass.yaml

helm upgrade --install cnpg cloudnative-pg --repo https://cloudnative-pg.github.io/charts/ \
  --version 0.30.0 --kubeconfig .secrets/kubeconfig -n cnpg-system --create-namespace \
  -f platform/cloudnative-pg/values.yaml --wait

kubectl --kubeconfig .secrets/kubeconfig apply -f platform/postgres/namespace.yaml
kubectl --kubeconfig .secrets/kubeconfig apply -f platform/postgres/cluster.yaml
kubectl --kubeconfig .secrets/kubeconfig -n postgres wait cluster.postgresql.cnpg.io/pg-blue \
  --for=condition=Ready --for=jsonpath='{.status.readyInstances}'=3 --timeout=10m
kubectl --kubeconfig .secrets/kubeconfig -n postgres get pods,pvc -o wide
```

Expect three `Bound` claims and one ready PostgreSQL pod per zone. Applications
use `pg-blue-rw.postgres.svc.cluster.local:5432`. For temporary access from
the host at `127.0.0.1:15432`, run this command.

```bash
kubectl --kubeconfig .secrets/kubeconfig -n postgres port-forward \
  --address 127.0.0.1 svc/pg-blue-rw 15432:5432
```

## Updating the router

Repeat step 3 after inventory changes. For Nix-only changes, run just the final
build. Then repeat step 4. A changed image hash triggers replacement of the
router disk and VM. Local changes inside the VM are lost. Verify any changed SSH
host key before trusting it.

If SSH is unavailable, inspect the serial console. Press `Ctrl+]` to detach.

```bash
virsh -c qemu:///system console lab-router
```
