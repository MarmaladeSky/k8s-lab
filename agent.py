#!/usr/bin/env python3
"""List, add or remove the AI agents on the lab-agents VM."""

import argparse
import base64
import getpass
import json
import re
import subprocess
import sys

import yaml

from deploy import (
    ACCESS_API,
    AGENTS_IP,
    FORGEJO_ADMIN,
    ROOT,
    SSH,
    commit_files,
    create_repository,
    forgejo_request,
    forgejo_write,
    output,
    protect_master,
    read_files,
    wait_for,
)

HANDBOOK = ROOT / "agents"
HANDBOOK_API = f"/api/v1/repos/{FORGEJO_ADMIN}/agents"
GROUP = "groups/developers.yaml"
HOMES = "/var/lib/private/agents"
STARTED = "/var/lib/started-agents"
PROVIDERS = {"claude": "anthropic", "codex": "openai", "pi": None}


def list_agents():
    command = (
        f"cd {HOMES} && for file in *.json; do"
        ' [ -e "$file" ] || continue; name=${file%.json};'
        " jq -c --arg name $name"
        " --arg active $(systemctl show -P ActiveState agent@$name)"
        ' --arg status "$(systemctl show -P StatusText agent@$name)"'
        " 'del(.token) + {$name, $active, $status}' $file; done"
    )
    row = "{:<12} {:<12} {:<8} {:<32} {}".format
    print(row("NAME", "ROLE", "HARNESS", "MODEL", "STATE"))
    for agent in map(json.loads, on_vm(command).splitlines()):
        states = {"active": agent["status"], "inactive": "stopped"}
        state = states.get(agent["active"], "can't start, trying again")
        model = agent["model"] or "default"
        print(row(agent["name"], agent["role"], agent["harness"], model, state))


def add(name, role, harness, model):
    provider = PROVIDERS[harness] or (model or "").partition("/")[0]
    if not provider or (harness == "pi" and "/" not in model):
        raise RuntimeError("pi needs --model <provider>/<model>")
    token = read_token(provider)
    stored = json.loads(on_vm(f"cat {HOMES}/{name}.json 2>/dev/null || echo '{{}}'"))
    if not token and stored.get("provider") == provider:
        token = stored["token"]
    if not token:
        raise RuntimeError(f"{name} needs an LLM token for {provider}")
    settings = {
        "role": role,
        "harness": harness,
        "provider": provider,
        "model": model,
        "token": token,
    }
    print(f"Saving {name} on lab-agents")
    public_key = on_vm(
        f"umask 077 && cd {HOMES} && cat > {name}.json"
        f" && ([ -e {name}.key ] || ssh-keygen -q -t ed25519 -N '' -f {name}.key)"
        f" && ssh-keygen -y -f {name}.key | cut -d' ' -f1,2",
        input=json.dumps(settings),
    )
    publish_handbook()
    grant_access(name, role, public_key)
    wait_for(
        f"{name} to sign in, which takes up to two minutes",
        *SSH,
        f"root@{AGENTS_IP}",
        f"CREDENTIALS_DIRECTORY= ssh -i {HOMES}/{name}.key -T token@secrets.lab.test > /dev/null"
        f" && systemctl restart agent@{name}"
        f" && mkdir -p {STARTED} && touch {STARTED}/{name}",
    )
    print(f"{name} is waiting for events")


def remove(name, yes):
    if on_vm(f"[ -e {HOMES}/{name}.json ] && echo found || true") != "found":
        raise RuntimeError(f"There is no agent {name}")
    print(f"This deletes {name}'s access, key, LLM token, home folder and private notes.")
    if not yes and input(f"Type {name} to continue: ") != name:
        raise SystemExit("Cancelled.")
    on_vm(f"systemctl stop agent@{name}; rm -f {STARTED}/{name}")
    revoke_access(name)
    on_vm(f"cd {HOMES} && rm -rf {name} /var/lib/agents/{name} {name}.key {name}.key.pub {name}.json")
    print(f"{name} is removed. Revoke the LLM token at its provider.")


def on_vm(command, **options):
    return output(*SSH, f"root@{AGENTS_IP}", command, **options)


def read_token(provider):
    if sys.stdin.isatty():
        return getpass.getpass(f"LLM token for {provider}: ").strip()
    return sys.stdin.readline().strip()


# Forgejo


def read_file(api, path):
    """Return a file's text and version, or nothing if it doesn't exist."""
    try:
        request = forgejo_request(f"{api}/contents/{path}")
        file = json.loads(output(*request, stderr=subprocess.PIPE))
    except subprocess.CalledProcessError as error:
        if "404" in error.stderr:
            return None, None
        raise
    return base64.b64decode(file["content"]).decode(), file["sha"]


def publish_handbook():
    if read_file(HANDBOOK_API, "AGENTS.md")[0]:
        return
    create_repository("agents")
    names = [str(path.relative_to(HANDBOOK)) for path in sorted(HANDBOOK.rglob("*.md"))]
    commit_files(HANDBOOK_API, read_files(HANDBOOK, names), "Add the handbook")
    protect_master(HANDBOOK_API)


def grant_access(name, role, public_key):
    person = f"people/{name}.pub"
    current = read_file(ACCESS_API, person)[0]
    if current and not current.startswith(public_key):
        raise RuntimeError(f"{person} in access holds another key")
    members = yaml.safe_load(read_file(ACCESS_API, GROUP)[0])
    if name not in members:
        members.append(name)
    change_access(
        f"Add {name}", {person: f"{public_key} {role}\n", GROUP: yaml.safe_dump(members)}
    )


def revoke_access(name):
    members = yaml.safe_load(read_file(ACCESS_API, GROUP)[0])
    members = [member for member in members if member != name]
    change_access(
        f"Remove {name}", {f"people/{name}.pub": None, GROUP: yaml.safe_dump(members)}
    )


def change_access(message, contents):
    """Commit the files that differ. A file without content is deleted."""
    files = []
    for path, content in contents.items():
        current, version = read_file(ACCESS_API, path)
        if content == current:
            continue
        file = {"path": path, "operation": "update" if version else "create"}
        if version:
            file["sha"] = version
        if content is None:
            file["operation"] = "delete"
        else:
            file["content"] = base64.b64encode(content.encode()).decode()
        files.append(file)
    if files:
        print(f"{message} in access")
        body = {"branch": "master", "message": message, "files": files}
        forgejo_write(f"{ACCESS_API}/contents", body)


def agent_name(text):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,19}", text):
        raise argparse.ArgumentTypeError(
            "use up to 20 lowercase letters, digits and hyphens"
        )
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show all agents and what they are doing")
    command = commands.add_parser("add", help="add an agent or change its settings")
    command.add_argument("name", type=agent_name)
    roles = sorted(path.stem for path in (HANDBOOK / "roles").glob("*.md"))
    command.add_argument("role", choices=roles)
    command.add_argument("--harness", choices=sorted(PROVIDERS), required=True)
    command.add_argument("--model", help="pi needs <provider>/<model>")
    command = commands.add_parser("remove", help="delete an agent and its notes")
    command.add_argument("name", type=agent_name)
    command.add_argument("--yes", action="store_true", help="skip confirmation")
    options = vars(parser.parse_args())
    action = {"list": list_agents, "add": add, "remove": remove}[options.pop("command")]
    try:
        action(**options)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Failed: {error}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("Cancelled.")


if __name__ == "__main__":
    main()
