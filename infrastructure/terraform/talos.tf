locals {
  talos_version = "v1.14.8"
  talos_iso_url = "https://github.com/siderolabs/talos/releases/download/${local.talos_version}/metal-amd64.iso"
}

resource "libvirt_volume" "talos_iso" {
  name = "talos-${local.talos_version}.iso"
  pool = libvirt_pool.lab.name

  create = {
    content = {
      url = local.talos_iso_url
    }
  }
}
