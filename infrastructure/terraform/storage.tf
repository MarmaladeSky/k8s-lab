resource "libvirt_pool" "lab" {
  name = "k8s-lab"
  type = "dir"

  target = {
    path = abspath(var.storage_pool_path)
  }
}

resource "libvirt_volume" "node" {
  for_each = local.active_nodes

  name     = "${each.key}.qcow2"
  pool     = libvirt_pool.lab.name
  capacity = 20 * 1024 * 1024 * 1024

  target = {
    format = {
      type = "qcow2"
    }
  }
}

resource "libvirt_volume" "data" {
  for_each = {
    for name, node in local.active_nodes :
    name => node if node.role == "worker"
  }

  name     = "${each.key}-data.qcow2"
  pool     = libvirt_pool.lab.name
  capacity = 50 * 1024 * 1024 * 1024

  target = {
    format = {
      type = "qcow2"
    }
  }
}
