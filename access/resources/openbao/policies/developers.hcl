path "secret/data/dev/*" {
  capabilities = ["read"]
}

path "secret/metadata/dev/*" {
  capabilities = ["read", "list"]
}

path "identity/oidc/token/grafana" {
  capabilities = ["read"]
}

path "identity/oidc/token/kubernetes" {
  capabilities = ["read"]
}
