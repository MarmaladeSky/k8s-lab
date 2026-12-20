resource "libvirt_pool" "lab" {
  name = "k8s-lab"
  type = "dir"

  target = {
    path = "/var/lib/libvirt/k8s-lab"
  }
}
