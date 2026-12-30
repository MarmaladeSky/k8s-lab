locals {
  router = {
    name   = "lab-router"
    vcpu   = 1
    memory = 512

    wan = {
      mac = "52:54:00:00:00:01"
      ip  = "192.168.200.2"
    }
  }

  router_image_dir = "${path.module}/images/router"
  # Inventory and teardown must also work before (or after) the image exists.
  router_image = try("${local.router_image_dir}/${one(fileset(local.router_image_dir, "*.qcow2"))}", null)

  router_lans = {
    for az, network in local.availability_zones :
    az => {
      ip     = cidrhost(network.cidr, 1)
      cidr   = network.cidr
      bridge = network.bridge
      mac    = network.router_mac
    }
  }

  router_interfaces = concat(
    [{
      mac    = { address = local.router.wan.mac }
      source = { network = { network = libvirt_network.wan.name } }
      model  = { type = "virtio" }
    }],
    [
      for az, lan in local.router_lans : {
        mac    = { address = lan.mac }
        source = { network = { network = libvirt_network.az[az].name } }
        model  = { type = "virtio" }
      }
    ],
    [{
      mac    = { address = local.management.router_mac }
      source = { network = { network = libvirt_network.mgmt.name } }
      model  = { type = "virtio" }
    }]
  )
}

resource "terraform_data" "router_image" {
  triggers_replace = local.router_image == null ? null : filesha256(local.router_image)

  lifecycle {
    precondition {
      condition     = local.router_image != null
      error_message = "Build exactly one router QCOW2 image in images/router before applying."
    }
  }
}

resource "libvirt_volume" "router" {
  name = "router.qcow2"
  pool = libvirt_pool.lab.name

  lifecycle {
    replace_triggered_by = [terraform_data.router_image]
  }

  target = {
    format = {
      type = "qcow2"
    }
  }

  create = local.router_image == null ? null : {
    content = {
      url = "file://${abspath(local.router_image)}"
    }
  }
}

resource "libvirt_domain" "router" {
  name        = local.router.name
  type        = "kvm"
  vcpu        = local.router.vcpu
  memory      = local.router.memory
  memory_unit = "MiB"
  running     = true

  lifecycle {
    replace_triggered_by = [libvirt_volume.router]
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
    interfaces = local.router_interfaces

    consoles = [{
      type = "pty"
      target = {
        type = "serial"
        port = 0
      }
    }]

    disks = [{
      driver = {
        name = "qemu"
        type = "qcow2"
      }

      source = {
        volume = {
          pool   = libvirt_volume.router.pool
          volume = libvirt_volume.router.name
        }
      }

      target = {
        dev = "vda"
        bus = "virtio"
      }
    }]
  }
}
