locals {
  management_vms = {
    git        = { mac = "52:54:00:04:00:10", vcpu = 4, memory = 6144 }
    identity   = { mac = "52:54:00:04:00:11", vcpu = 1, memory = 1024 }
    monitoring = { mac = "52:54:00:04:00:12", vcpu = 2, memory = 2048 }
    agents     = { mac = "52:54:00:04:00:13", vcpu = 2, memory = 4096 }
  }
  # Terraform does not own these files, so they survive destroy.
  persistent_disks = {
    git    = "images.img"
    agents = "agents.img"
  }
  # Inventory and teardown must also work before (or after) the images exist.
  management_images = {
    for name in keys(local.management_vms) :
    name => try("${path.module}/images/${name}/${one(fileset("${path.module}/images/${name}", "*.qcow2"))}", null)
  }
}

resource "terraform_data" "management_image" {
  for_each = local.management_images

  triggers_replace = each.value == null ? null : filesha256(each.value)

  lifecycle {
    precondition {
      condition     = each.value != null
      error_message = "Build exactly one QCOW2 image in images/${each.key} before applying."
    }
  }
}

resource "libvirt_volume" "management" {
  for_each = local.management_images

  name = "${each.key}.qcow2"
  pool = libvirt_pool.lab.name

  lifecycle {
    replace_triggered_by = [terraform_data.management_image[each.key]]
  }

  target = {
    format = {
      type = "qcow2"
    }
  }

  create = each.value == null ? null : {
    content = {
      url = "file://${abspath(each.value)}"
    }
  }
}

resource "libvirt_domain" "management" {
  for_each = local.management_vms

  name        = "lab-${each.key}"
  type        = "kvm"
  vcpu        = each.value.vcpu
  memory      = each.value.memory
  memory_unit = "MiB"
  running     = true

  lifecycle {
    replace_triggered_by = [libvirt_volume.management[each.key]]
  }

  features = {
    acpi = true
    apic = {}
  }

  os = {
    type      = "hvm"
    type_arch = "x86_64"
  }

  cpu = {
    mode = "host-passthrough"
  }

  devices = {
    interfaces = [{
      mac    = { address = each.value.mac }
      source = { network = { network = libvirt_network.mgmt.name } }
      model  = { type = "virtio" }
    }]

    consoles = [{
      type   = "pty"
      target = { type = "serial", port = 0 }
    }]

    disks = concat(
      [{
        driver = { name = "qemu", type = "qcow2" }

        source = {
          volume = {
            pool   = libvirt_volume.management[each.key].pool
            volume = libvirt_volume.management[each.key].name
          }
        }

        target = { dev = "vda", bus = "virtio" }
      }],
      [for disk in compact([lookup(local.persistent_disks, each.key, "")]) : {
        driver = { name = "qemu", type = "raw" }
        source = { file = { file = abspath("${path.module}/../../.cache/${disk}") } }
        target = { dev = "vdb", bus = "virtio" }
      }]
    )
  }
}
