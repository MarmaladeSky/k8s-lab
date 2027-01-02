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

  people = toset([
    for file in fileset("${local.access}/people", "*.pub") : trimsuffix(file, ".pub")
  ])

  groups = {
    for file in fileset("${local.access}/groups", "*.yaml") :
    trimsuffix(file, ".yaml") => yamldecode(file("${local.access}/groups/${file}"))
  }
}

check "group_members" {
  assert {
    condition     = length(setsubtract(flatten(values(local.groups)), local.people)) == 0
    error_message = "Groups list people without a key in people/."
  }
}

data "vault_auth_backend" "token" {
  path = "token"
}

resource "vault_identity_entity" "person" {
  for_each = local.people

  name     = each.key
  metadata = { email = "${each.key}@lab.test" }
}

resource "vault_identity_entity_alias" "person" {
  for_each = local.people

  name           = each.key
  mount_accessor = data.vault_auth_backend.token.accessor
  canonical_id   = vault_identity_entity.person[each.key].id
}

resource "vault_token_auth_backend_role" "people" {
  depends_on = [vault_identity_entity_alias.person]

  role_name              = "people"
  allowed_entity_aliases = local.people
  allowed_policies       = ["default"]
  orphan                 = true
  renewable              = false
  token_explicit_max_ttl = 3600
}

resource "vault_policy" "issue_tokens" {
  name   = "issue-tokens"
  policy = <<-EOT
    path "auth/token/create/people" {
      capabilities = ["update"]
    }
  EOT
}

resource "vault_identity_group" "group" {
  for_each = local.groups

  name              = each.key
  policies          = [each.key]
  member_entity_ids = [for name in setintersection(each.value, local.people) : vault_identity_entity.person[name].id]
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

locals {
  # Services that accept a token directly, without a browser.
  token_services = toset(["grafana", "kubernetes"])

  # Services with a website, and where each one expects people back after signing in.
  websites = {
    argocd  = "https://argocd.lab.test/auth/callback"
    forgejo = "https://git.lab.test/user/oauth2/OpenBao/callback"
    grafana = "https://grafana.lab.test/login/generic_oauth"
  }
}

resource "vault_identity_oidc_key" "lab" {
  name               = "lab"
  allowed_client_ids = local.token_services
}

resource "vault_identity_oidc_role" "service" {
  for_each = local.token_services

  name      = each.key
  key       = vault_identity_oidc_key.lab.name
  client_id = each.key
  ttl       = 300
  template  = "{\"username\": {{identity.entity.name}}, \"email\": {{identity.entity.metadata.email}}, \"groups\": {{identity.entity.groups.names}}}"
}

resource "vault_identity_oidc_scope" "profile" {
  name     = "profile"
  template = "{\"nickname\": {{identity.entity.name}}, \"email\": {{identity.entity.metadata.email}}, \"groups\": {{identity.entity.groups.names}}}"
}

resource "vault_identity_oidc_client" "website" {
  for_each = local.websites

  name          = each.key
  redirect_uris = [each.value]
  assignments   = ["allow_all"]
  # Argo CD signs in with PKCE, so it needs no client secret.
  client_type  = each.key == "argocd" ? "public" : "confidential"
  id_token_ttl = 12 * 3600
}

resource "vault_identity_oidc_provider" "lab" {
  name               = "lab"
  allowed_client_ids = [for client in vault_identity_oidc_client.website : client.client_id]
  scopes_supported   = [vault_identity_oidc_scope.profile.name]
}

resource "vault_jwt_auth_backend" "kubernetes" {
  path                   = "kubernetes"
  jwt_validation_pubkeys = [file("${path.root}/kubernetes.pem")]
}

resource "vault_jwt_auth_backend_role" "applications" {
  backend         = vault_jwt_auth_backend.kubernetes.path
  role_name       = "applications"
  role_type       = "jwt"
  user_claim      = "sub"
  bound_audiences = ["openbao"]
  bound_claims    = { "/kubernetes.io/serviceaccount/name" = "secrets" }
  claim_mappings  = { "/kubernetes.io/namespace" = "namespace" }
  token_policies  = [vault_policy.applications.name]
  token_ttl       = 300
  token_max_ttl   = 300
}

locals {
  namespace = "{{identity.entity.aliases.${vault_jwt_auth_backend.kubernetes.accessor}.metadata.namespace}}"
}

resource "vault_policy" "applications" {
  name   = "applications"
  policy = <<-EOT
    path "secret/data/apps/${local.namespace}/*" {
      capabilities = ["read"]
    }

    path "secret/data/services/${local.namespace}/*" {
      capabilities = ["read"]
    }

    path "secret/data/services/+/${local.namespace}" {
      capabilities = ["read"]
    }
  EOT
}
