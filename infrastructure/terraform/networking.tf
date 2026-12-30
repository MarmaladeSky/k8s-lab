resource "libvirt_network" "az" {
  for_each = local.availability_zones

  name      = each.key
  autostart = true

  bridge = {
    name = each.value.bridge
  }
}

resource "libvirt_network" "mgmt" {
  name      = "lab-mgmt"
  autostart = true

  bridge = {
    name = local.management.bridge
  }

  # The host joins the bridge at .2. The router at .1 provides DHCP and DNS.
  ips = [{
    address = cidrhost(local.management.cidr, 2)
    netmask = cidrnetmask(local.management.cidr)
  }]

  dns = {
    enable = "no"
  }
}

resource "libvirt_network" "wan" {
  name      = "lab-wan"
  autostart = true

  forward = {
    mode = "nat"
  }

  bridge = {
    name = "br-lab-wan"
  }

  ips = [{
    address = "192.168.200.1"
    netmask = "255.255.255.0"

    dhcp = {
      ranges = [{
        start = "192.168.200.100"
        end   = "192.168.200.199"
      }]

      hosts = [{
        name = local.router.name
        mac  = local.router.wan.mac
        ip   = local.router.wan.ip
      }]
    }
  }]
}
