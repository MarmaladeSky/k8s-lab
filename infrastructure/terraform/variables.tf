variable "storage_pool_path" {
  description = "Directory for the lab's VM disks."
  type        = string
  default     = "../../.storage"
  nullable    = false

  validation {
    condition = var.storage_pool_path == "../../.storage" || (
      startswith(var.storage_pool_path, "/") && abspath(var.storage_pool_path) != "/"
    )
    error_message = "Use an absolute path other than / for custom storage."
  }
}
