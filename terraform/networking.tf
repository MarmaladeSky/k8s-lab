locals {
  availability_zones = {
    az-a = {
      cidr       = "192.168.101.0/24"
      bridge     = "br-az-a"
      router_mac = "52:54:00:01:00:01"
    }
    az-b = {
      cidr       = "192.168.102.0/24"
      bridge     = "br-az-b"
      router_mac = "52:54:00:02:00:01"
    }
    az-c = {
      cidr       = "192.168.103.0/24"
      bridge     = "br-az-c"
      router_mac = "52:54:00:03:00:01"
    }
  }
}

resource "libvirt_network" "az" {
  for_each = local.availability_zones

  name      = each.key
  autostart = true

  bridge = {
    name = each.value.bridge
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
