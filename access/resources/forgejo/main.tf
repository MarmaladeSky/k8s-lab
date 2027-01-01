terraform {
  backend "local" {}

  required_providers {
    gitea = {
      source = "go-gitea/gitea"
    }
  }
}

locals {
  people = {
    for file in fileset("${path.root}/../../people", "*.pub") :
    trimsuffix(file, ".pub") => regex("^\\S+ \\S+", file("${path.root}/../../people/${file}"))
  }
}

resource "gitea_user" "person" {
  for_each = local.people

  username             = each.key
  login_name           = each.key
  email                = "${each.key}@lab.test"
  password             = "Aa1!${uuid()}"
  must_change_password = false

  lifecycle {
    ignore_changes = [password]
  }
}

resource "gitea_public_key" "person" {
  for_each = local.people

  title    = "access"
  username = gitea_user.person[each.key].username
  key      = each.value
}
