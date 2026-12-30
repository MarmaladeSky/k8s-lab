locals {
  # The deployer reads this through terraform console before building the router.
  router_inventory = {
    dhcp_hosts = [
      for name, node in local.nodes :
      "${node.mac},${name},${local.node_ips[name]}"
    ]
    control_planes = {
      for name, node in local.nodes :
      name => local.node_ips[name]
      if node.role == "controlplane"
    }
  }
}

output "dhcp_hosts" {
  value = local.router_inventory.dhcp_hosts
}

output "control_planes" {
  value = local.router_inventory.control_planes
}

output "node_topology" {
  value = {
    for name, node in local.active_nodes :
    name => {
      ip     = local.node_ips[name]
      region = local.region
      zone   = node.az
    }
  }
}

