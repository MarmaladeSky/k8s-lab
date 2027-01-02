"""Wait for news in Forgejo and start the agent's harness for each event."""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_ssh_private_key,
)

ADMIN = "lab-admin"
FORGEJO = "https://git.lab.test"
ATTEMPTS = 3
KEY = Path(os.environ.get("CREDENTIALS_DIRECTORY", "")) / "key"
HOME = Path.home()
STATE = HOME / ".launcher.json"

# The variable each harness reads its LLM token from, and its unattended mode.
HARNESSES = {
    "claude": ("ANTHROPIC_API_KEY", "claude", "-p", "--dangerously-skip-permissions"),
    "codex": (
        "CODEX_API_KEY",
        "codex",
        "exec",
        "--skip-git-repo-check",
        "--dangerously-bypass-approvals-and-sandbox",
    ),
    "pi": ("LLM_TOKEN", "pi", "-p"),
}


def main():
    name = sys.argv[1]
    settings = json.loads((KEY.parent / "settings").read_text()) | {"name": name}
    sign_in_tea()
    prepare_harness(settings)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    while True:
        threads = forgejo("/notifications?limit=50")
        report("--ready", "--status=waiting")
        for thread in reversed(threads):
            handle(thread, settings, state)
            STATE.write_text(json.dumps(state))
        time.sleep(60)


def run(*args, **options):
    return subprocess.run(args, check=True, text=True, **options)


def report(*flags):
    run("systemd-notify", *flags)


def sign_in_tea():
    """Let the agent use tea. Its login from before a redeploy is no longer valid."""
    shutil.rmtree(HOME / ".config/tea", ignore_errors=True)
    fingerprint = sign(b"")[0]
    run(
        *("tea", "login", "add", "--name", "lab", "--url", FORGEJO),
        *("--ssh-key", str(KEY), "--ssh-agent-key", fingerprint),
    )


def prepare_harness(settings):
    """Pi looks up the token by the name of the variable, for any provider."""
    if settings["harness"] == "pi":
        folder = HOME / ".pi/agent"
        folder.mkdir(parents=True, exist_ok=True)
        login = {settings["provider"]: {"type": "api_key", "key": "LLM_TOKEN"}}
        (folder / "auth.json").write_text(json.dumps(login))


def sign(message):
    """Return the SSH key's fingerprint and its signature of the message."""
    key = load_ssh_private_key(KEY.read_bytes(), password=None)
    public = key.public_key().public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH)
    digest = hashlib.sha256(base64.b64decode(public.split()[1])).digest()
    fingerprint = "SHA256:" + base64.b64encode(digest).decode().rstrip("=")
    return fingerprint, base64.b64encode(key.sign(message)).decode()


def forgejo(path, method="GET", body=None):
    """Send a request signed with the SSH key, which Forgejo accepts like a token."""
    path = f"/api/v1{path}"
    created = int(time.time())
    fingerprint, signature = sign(
        f"(request-target): {method.lower()} {path}\n"
        f"(created): {created}\n(expires): {created + 30}".encode()
    )
    headers = {
        "Content-Type": "application/json",
        "Signature": f'keyId="{fingerprint}",algorithm="hs2019",created={created},'
        f'expires={created + 30},headers="(request-target) (created) (expires)",'
        f'signature="{signature}"',
    }
    data = json.dumps(body).encode() if body else None
    with urlopen(Request(FORGEJO + path, data, headers, method=method), timeout=30) as reply:
        return json.loads(reply.read() or "null")


def handle(thread, settings, state):
    """Mark the thread as read unless the work failed or something new happened."""
    path = f"/notifications/threads/{thread['id']}"
    known = state.get(str(thread["id"]), {"seen": None, "failures": 0})
    reason, issue = find_reason(thread, settings["name"], known["seen"])
    if reason and not work(reason, issue, settings):
        known["failures"] += 1
        state[str(thread["id"])] = known
        if known["failures"] < ATTEMPTS:
            return
        ask_for_help(issue, settings["name"])
    state[str(thread["id"])] = {"seen": thread["updated_at"], "failures": 0}
    if forgejo(path)["updated_at"] == thread["updated_at"]:
        forgejo(path, "PATCH")


def find_reason(thread, name, seen):
    """Return why the thread concerns the agent, if it does, and its issue."""
    subject = re.search(r"/repos/(.+)/(?:issues|pulls)/(\d+)$", thread["subject"]["url"])
    if not subject:
        return None, None
    path = "/repos/{}/issues/{}".format(*subject.groups())
    issue = forgejo(path) | {"path": path, "reference": "{}#{}".format(*subject.groups())}
    if name in [person["login"] for person in issue["assignees"] or []]:
        return "There is news on a task assigned to you", issue
    news = [item for item in [issue, *timeline(path)] if is_new(item, name, seen)]
    if any(asks_for_review(item, name) for item in news):
        return "Your review is requested", issue
    if any(mentions(item["body"], name) for item in news):
        return "You were mentioned", issue
    return None, issue


def timeline(path):
    page = 1
    while items := forgejo(f"{path}/timeline?limit=50&page={page}"):
        for item in items:
            yield item
            if item["type"] == "review":
                review = f"{path.replace('/issues/', '/pulls/')}/reviews/{item['review_id']}"
                yield from forgejo(f"{review}/comments") or []
        page += 1


def is_new(item, name, seen):
    created = datetime.fromisoformat(item["created_at"])
    return item["user"]["login"] != name and (
        not seen or created > datetime.fromisoformat(seen)
    )


def asks_for_review(item, name):
    return (
        item.get("type") == "review_request"
        and not item["removed_assignee"]
        and (item["assignee"] or {}).get("login") == name
    )


def mentions(text, name):
    return re.search(rf"(?<![\w/-])@{name}(?![\w-])", text or "", re.IGNORECASE)


def work(reason, issue, settings):
    """Run one session and return whether it succeeded."""
    print(f"{reason}: {issue['reference']}")
    report(f"--status=working on {issue['reference']}")
    refresh_handbook()
    variable, *command = HARNESSES[settings["harness"]]
    if settings["model"]:
        command += ["--model", settings["model"]]
    prompt = (
        f"You are {settings['name']}, a {settings['role']} in the lab. "
        "Read handbook/AGENTS.md first and follow it. "
        f"Your role is described in handbook/roles/{settings['role']}.md.\n\n"
        f"{reason}: {issue['title']}\n{issue['html_url']}"
    )
    session = subprocess.run(
        ["timeout", "--kill-after=1m", "1h", *command, prompt],
        env=os.environ | {variable: settings["token"]},
        stdin=subprocess.DEVNULL,
    )
    print(f"Session on {issue['reference']} ended with {session.returncode}")
    report("--status=waiting")
    return session.returncode == 0


def refresh_handbook():
    handbook = HOME / "handbook"
    if not handbook.exists():
        run("git", "clone", "--quiet", f"{FORGEJO}/{ADMIN}/agents.git", str(handbook))
    run("git", "-C", str(handbook), "fetch", "--quiet")
    run("git", "-C", str(handbook), "reset", "--quiet", "--hard", "origin/master")
    run(
        *("curl", "-fsS", "--output", "/tmp/kubeconfig.json"),
        f"{FORGEJO}/{ADMIN}/gitops/raw/branch/master/kubeconfig.json",
    )


def ask_for_help(issue, name):
    text = (
        f"@{ADMIN} I failed {ATTEMPTS} times here. My log is in Grafana under the unit "
        f"`agent@{name}.service`. Mention me to try again."
    )
    forgejo(f"{issue['path']}/comments", "POST", {"body": text})


if __name__ == "__main__":
    main()
