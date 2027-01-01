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

  groups = {
    for file in fileset("${path.root}/../../groups", "*.yaml") :
    trimsuffix(file, ".yaml") => yamldecode(file("${path.root}/../../groups/${file}"))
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

resource "gitea_org" "lab" {
  name = "lab"
}

resource "gitea_repository" "tasks" {
  username = gitea_org.lab.name
  name     = "tasks"
}

resource "gitea_team" "group" {
  for_each = local.groups

  name         = each.key
  organisation = gitea_org.lab.name
  permission   = "write"
  units        = "repo.issues"
  repositories = [gitea_repository.tasks.name]
}

resource "gitea_team_members" "group" {
  for_each = local.groups

  team_id = gitea_team.group[each.key].id
  members = [for name in setintersection(each.value, keys(local.people)) : gitea_user.person[name].username]
}
