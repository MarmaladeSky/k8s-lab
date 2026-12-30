locals {
  git_image_dir = "${path.module}/images/git"
  # Inventory and teardown must also work before (or after) the image exists.
  git_image = try("${local.git_image_dir}/${one(fileset(local.git_image_dir, "*.qcow2"))}", null)
}

resource "terraform_data" "git_image" {
  triggers_replace = local.git_image == null ? null : filesha256(local.git_image)

  lifecycle {
    precondition {
      condition     = local.git_image != null
      error_message = "Build exactly one Forgejo QCOW2 image in images/git before applying."
    }
  }
}

resource "libvirt_volume" "git" {
  name = "git.qcow2"
  pool = libvirt_pool.lab.name

  lifecycle {
    replace_triggered_by = [terraform_data.git_image]
  }

  target = {
    format = {
      type = "qcow2"
    }
  }

  create = local.git_image == null ? null : {
    content = {
      url = "file://${abspath(local.git_image)}"
    }
  }
}

resource "libvirt_domain" "git" {
  name        = "lab-git"
  type        = "kvm"
  vcpu        = 4
  memory      = 6144
  memory_unit = "MiB"
  running     = true

  lifecycle {
    replace_triggered_by = [libvirt_volume.git]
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
      mac    = { address = "52:54:00:04:00:10" }
      source = { network = { network = libvirt_network.mgmt.name } }
      model  = { type = "virtio" }
    }]

    consoles = [{
      type   = "pty"
      target = { type = "serial", port = 0 }
    }]

    disks = [
      {
        driver = { name = "qemu", type = "qcow2" }

        source = {
          volume = {
            pool   = libvirt_volume.git.pool
            volume = libvirt_volume.git.name
          }
        }

        target = { dev = "vda", bus = "virtio" }
      },
      {
        # Image cache. Terraform does not own this file, so it survives destroy.
        driver = { name = "qemu", type = "raw" }
        source = { file = { file = abspath("${path.module}/../../.cache/images.img") } }
        target = { dev = "vdb", bus = "virtio" }
      }
    ]
  }
}
