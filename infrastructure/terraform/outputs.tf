output "dhcp_hosts" {
  value = [
    for name, node in local.nodes :
    "${node.mac},${name},${local.node_ips[name]}"
  ]
}

output "control_planes" {
  value = {
    for name, node in local.nodes :
    name => local.node_ips[name]
    if node.role == "controlplane"
  }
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

