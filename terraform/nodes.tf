locals {
  nodes = {
    cp-1 = {
      role    = "controlplane"
      az      = "az-a"
      hostnum = 10
      mac     = "52:54:00:01:00:10"
    }
    worker-1 = {
      role    = "worker"
      az      = "az-a"
      hostnum = 21
      mac     = "52:54:00:01:00:21"
    }
    worker-2 = {
      role    = "worker"
      az      = "az-a"
      hostnum = 22
      mac     = "52:54:00:01:00:22"
    }

    cp-2 = {
      role    = "controlplane"
      az      = "az-b"
      hostnum = 10
      mac     = "52:54:00:02:00:10"
    }
    worker-3 = {
      role    = "worker"
      az      = "az-b"
      hostnum = 21
      mac     = "52:54:00:02:00:21"
    }
    worker-4 = {
      role    = "worker"
      az      = "az-b"
      hostnum = 22
      mac     = "52:54:00:02:00:22"
    }

    cp-3 = {
      role    = "controlplane"
      az      = "az-c"
      hostnum = 10
      mac     = "52:54:00:03:00:10"
    }
    worker-5 = {
      role    = "worker"
      az      = "az-c"
      hostnum = 21
      mac     = "52:54:00:03:00:21"
    }
    worker-6 = {
      role    = "worker"
      az      = "az-c"
      hostnum = 22
      mac     = "52:54:00:03:00:22"
    }
  }
  node_ips = {
    for name, node in local.nodes :
    name => cidrhost(local.availability_zones[node.az].cidr, node.hostnum)
  }

  active_nodes = {
    for name, node in local.nodes :
    name => node if node.role == "controlplane"
  }
}
