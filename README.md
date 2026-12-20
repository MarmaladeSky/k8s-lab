# Local Kubernetes lab

Terraform manages four libvirt networks and a NixOS router on a single KVM host. The inventory reserves addresses for three Talos control planes and six workers. This revision provisions the network and router only.

| Network | Subnet | Router address |
| --- | --- | --- |
| lab-wan | 192.168.200.0/24 | 192.168.200.2 |
| az-a | 192.168.101.0/24 | 192.168.101.1 |
| az-b | 192.168.102.0/24 | 192.168.102.1 |
| az-c | 192.168.103.0/24 | 192.168.103.1 |

The host provides NAT on `lab-wan` through `192.168.200.1`. The router provides DHCP, DNS, inter-zone routing and outbound NAT for the three isolated LANs.

## Prerequisites

Run the commands from the repository root. Use a Linux host with KVM, system libvirt, Nix with flakes enabled, Terraform, jq and OpenSSH. On NixOS, enable `virtualisation.libvirtd.enable` and add your account to the `libvirtd` group. Verify access as your regular user.

```bash
virsh -c qemu:///system list --all
ip route
```

Check for overlapping subnets before deployment. Keep Terraform state, generated images, DHCP JSON and SSH keys out of Git.

## First deployment

### 1. Prepare local files

Generate the lab key once. If you already have the key pair, reuse it.

```bash
mkdir -p .secrets terraform/images
chmod 700 .secrets
ssh-keygen -t ed25519 -f .secrets/k8s-lab -C k8s-lab
mv .secrets/k8s-lab.pub router/admin.pub
terraform -chdir=terraform init
```

### 2. Build a temporary image

Terraform needs a QCOW2 file to evaluate the router disk configuration. Nix needs the DHCP inventory that Terraform calculates. On a fresh clone, use an empty reservation list for the first build only. Skip this step if the image and inventory already exist.

```bash
printf '[]\n' > router/dhcp-hosts.json
nix build path:./router#nixosConfigurations.router.config.system.build.images.qemu \
  --out-link terraform/images/router
```

### 3. Export reservations and build the final image

Read the calculated reservations from a temporary Terraform plan. This avoids deploying the temporary image. The plan can contain sensitive data. Delete it after exporting and never apply it.

```bash
terraform -chdir=terraform plan -out=../.secrets/inventory.tfplan
terraform -chdir=terraform show -json ../.secrets/inventory.tfplan \
  | jq -e '.planned_values.outputs.dhcp_hosts.value | select(type == "array" and length == 9)' \
  > .secrets/dhcp-hosts.json && mv .secrets/dhcp-hosts.json router/dhcp-hosts.json
rm .secrets/inventory.tfplan
```

Stop if the export fails. Check that the file contains three reservations per zone, then rebuild.

```bash
cat router/dhcp-hosts.json
nix build path:./router#nixosConfigurations.router.config.system.build.images.qemu \
  --out-link terraform/images/router
```

### 4. Deploy and verify

Set `running = true` in `libvirt_domain.router`. Review the plan before approving.

```bash
terraform -chdir=terraform apply
virsh -c qemu:///system net-dhcp-leases lab-wan
ssh -i .secrets/k8s-lab -o UserKnownHostsFile=.secrets/known_hosts root@192.168.200.2
```

Inside the router, check the four interfaces, default route and services.

```bash
ip -br addr
ip route
systemctl is-active dnsmasq
systemctl --failed
sysctl net.ipv4.ip_forward
ping -c 3 example.com
```

Expect the addresses above, a default route via `192.168.200.1`, active dnsmasq, no failed units and forwarding set to 1. Client DHCP, DNS and NAT still need testing from a LAN VM.

## Updating the router

Repeat step 3 after inventory changes. For Nix-only changes, run just the final build. Then repeat step 4. A changed image hash triggers replacement of the router disk and VM. Local changes inside the VM are lost. Verify any changed SSH host key before trusting it.

If SSH is unavailable, inspect the serial console. Press `Ctrl+]` to detach.

```bash
virsh -c qemu:///system console lab-router
```
