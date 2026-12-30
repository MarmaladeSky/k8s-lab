locals {
  region = "lab-1"

  management = {
    cidr       = "192.168.100.0/24"
    bridge     = "br-lab-mgmt"
    router_mac = "52:54:00:04:00:01"
  }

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
