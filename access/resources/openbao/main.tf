terraform {
  backend "local" {}

  required_providers {
    vault = {
      source = "hashicorp/vault"
    }
  }
}

locals {
  access = "${path.root}/../.."

  people = {
    for file in fileset("${local.access}/people", "*.pub") :
    trimsuffix(file, ".pub") => regex("^\\S+ \\S+", file("${local.access}/people/${file}"))
  }

  groups = {
    for file in fileset("${local.access}/groups", "*.yaml") :
    trimsuffix(file, ".yaml") => yamldecode(file("${local.access}/groups/${file}"))
  }
}

check "group_members" {
  assert {
    condition     = length(setsubtract(flatten(values(local.groups)), keys(local.people))) == 0
    error_message = "Groups list people without a key in people/."
  }
}

resource "vault_auth_backend" "ssh" {
  type = "vault-plugin-auth-ssh"
  path = "ssh"
}

resource "vault_generic_endpoint" "ssh_config" {
  path                 = "auth/${vault_auth_backend.ssh.path}/config"
  ignore_absent_fields = true
  disable_delete       = true

  data_json = jsonencode({ secure_nonce = true })
}

resource "vault_generic_endpoint" "ssh_key" {
  for_each   = local.people
  depends_on = [vault_generic_endpoint.ssh_config]

  path                 = "auth/${vault_auth_backend.ssh.path}/role/${each.key}"
  ignore_absent_fields = true

  data_json = jsonencode({
    public_keys   = [each.value]
    token_ttl     = 3600
    token_max_ttl = 3600
  })
}

resource "vault_identity_entity" "person" {
  for_each = local.people

  name = each.key
}

resource "vault_identity_entity_alias" "ssh" {
  for_each = local.people

  name           = each.key
  mount_accessor = vault_auth_backend.ssh.accessor
  canonical_id   = vault_identity_entity.person[each.key].id
}

resource "vault_identity_group" "group" {
  for_each = local.groups

  name              = each.key
  policies          = [each.key]
  member_entity_ids = [for name in setintersection(each.value, keys(local.people)) : vault_identity_entity.person[name].id]
}

resource "vault_policy" "group" {
  for_each = fileset("${path.root}/policies", "*.hcl")

  name   = trimsuffix(each.key, ".hcl")
  policy = file("${path.root}/policies/${each.key}")
}

resource "vault_mount" "secret" {
  path = "secret"
  type = "kv-v2"
}
