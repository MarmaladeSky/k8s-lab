output "dhcp_hosts" {
  value = [
    for name, node in local.nodes :
    "${node.mac},${name},${local.node_ips[name]}"
  ]
}
