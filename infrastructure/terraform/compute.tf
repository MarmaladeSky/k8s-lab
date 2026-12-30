resource "libvirt_domain" "node" {
  for_each = local.active_nodes

  name        = each.key
  type        = "kvm"
  vcpu        = 2
  memory      = each.value.role == "controlplane" ? 3072 : 2048
  memory_unit = "MiB"
  running     = true

  features = {
    acpi = true
    apic = {}
  }

  os = {
    type         = "hvm"
    type_arch    = "x86_64"
    type_machine = "q35"
  }

  cpu = {
    mode = "host-passthrough"
  }

  devices = {
    interfaces = [{
      mac   = { address = each.value.mac }
      model = { type = "virtio" }

      source = {
        network = {
          network = libvirt_network.az[each.value.az].name
        }
      }
    }]

    consoles = [{
      type   = "pty"
      target = { type = "serial", port = 0 }
    }]

    disks = concat(
      [
        {
          device = "disk"
          driver = { name = "qemu", type = "qcow2" }

          source = {
            volume = {
              pool   = libvirt_volume.node[each.key].pool
              volume = libvirt_volume.node[each.key].name
            }
          }

          target = { dev = "vda", bus = "virtio" }
          boot   = { order = 1 }
        },
        {
          device    = "cdrom"
          read_only = true
          driver    = { name = "qemu", type = "raw" }

          source = {
            volume = {
              pool   = libvirt_volume.talos_iso.pool
              volume = libvirt_volume.talos_iso.name
            }
          }

          target = { dev = "sda", bus = "sata" }
          boot   = { order = 2 }
        }
      ],
      each.value.role == "worker" ? [
        {
          device = "disk"
          driver = { name = "qemu", type = "qcow2" }

          source = {
            volume = {
              pool   = libvirt_volume.data[each.key].pool
              volume = libvirt_volume.data[each.key].name
            }
          }

          target = { dev = "vdb", bus = "virtio" }
        }
      ] : []
    )
  }
}
