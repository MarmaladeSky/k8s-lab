#!/usr/bin/env python3
"""Create or remove the local KVM lab. Run from any working directory."""

import argparse
import base64
import fcntl
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from ipaddress import ip_network
from pathlib import Path
from textwrap import dedent
from urllib.parse import parse_qsl, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
TF = ROOT / "infrastructure/terraform"
MANAGEMENT = ROOT / "infrastructure/management"
IMAGES = TF / "images"
ROUTER_INVENTORY = MANAGEMENT / "inventory.json"
IMAGE_NAMES = ("router", "git", "identity", "monitoring", "agents")
TALOS = ROOT / "cluster/talos"
CACHE_DISK = ROOT / ".cache/images.img"
AGENTS_DISK = ROOT / ".cache/agents.img"
SECRETS = ROOT / ".secrets"
KEY = SECRETS / "k8s-lab"
PUBLIC_KEY = MANAGEMENT / "admin.pub"
GENERATED_KEY = SECRETS / ".generated-key"
APPLY_STARTED = SECRETS / ".apply-started"
KUBECONFIG = SECRETS / "kubeconfig"
ROOT_CA = SECRETS / "root-ca.crt"
ROOT_CA_KEY = SECRETS / "root-ca.key"
GATEWAY_CA = SECRETS / "gateway-ca.crt"
GATEWAY_CA_KEY = SECRETS / "gateway-ca.key"
FORGEJO_PASSWORD = SECRETS / "forgejo-admin-password"
GRAFANA_PASSWORD = SECRETS / "grafana-admin-password"
OPENBAO_INIT = SECRETS / "openbao-init.json"
STATE = TF / "terraform.tfstate"
BACKUP = TF / "terraform.tfstate.backup"

ROUTER_IP = "192.168.200.2"
GIT_IP = "192.168.100.10"
GIT_NAME = "git.lab.test"
CI_NAME = "ci.lab.test"
CI_URL = f"https://{CI_NAME}:8443"
IDENTITY_IP = "192.168.100.11"
SECRETS_NAME = "secrets.lab.test"
MONITORING_IP = "192.168.100.12"
MONITORING_NAMES = ("monitoring.lab.test", "grafana.lab.test", "ntfy.lab.test")
AGENTS_IP = "192.168.100.13"
FORGEJO_ADMIN = "lab-admin"
ACCESS = ROOT / "access"
ACCESS_FILES = (
    "groups/developers.yaml",
    "resources/forgejo/main.tf",
    "resources/openbao/main.tf",
    "resources/openbao/policies/developers.hcl",
)
ACCESS_API = f"/api/v1/repos/{FORGEJO_ADMIN}/access"
GITOPS_BOT = "gitops-bot"
GITOPS = ROOT / "gitops"
GITOPS_API = f"/api/v1/repos/{FORGEJO_ADMIN}/gitops"
NGINX_MANIFEST = "apps/nginx/nginx.yaml"
GITOPS_FILES = tuple(
    str(path.relative_to(GITOPS)) for path in sorted(GITOPS.rglob("*.yaml"))
)
EXAMPLE = ROOT / "nginx-example"
EXAMPLE_API = f"/api/v1/repos/{FORGEJO_ADMIN}/nginx-example"
GATEWAY_API = (
    "https://github.com/kubernetes-sigs/gateway-api/releases/download/"
    "v1.6.3/standard-install.yaml"
)
MANAGEMENT_DNS = "192.168.100.1"
MANAGEMENT_HOST_IP = "192.168.100.2"
CONTROL_PLANES = ("cp-1", "cp-2", "cp-3")
WORKERS = ("worker-1", "worker-2", "worker-3", "worker-4", "worker-5", "worker-6")
NODES = CONTROL_PLANES + WORKERS
VMS = tuple(f"lab-{name}" for name in IMAGE_NAMES) + NODES
SUBNETS = (
    "192.168.200.0/24",
    "192.168.100.0/24",
    "192.168.101.0/24",
    "192.168.102.0/24",
    "192.168.103.0/24",
)
VIRSH = ("virsh", "--connect", "qemu:///system")
TERRAFORM = ("terraform", f"-chdir={TF}")
KUBECTL = ("kubectl", "--kubeconfig", KUBECONFIG)
SSH = (
    "ssh",
    "-F",
    "/dev/null",
    "-i",
    KEY,
    "-oIdentitiesOnly=yes",
    "-oBatchMode=yes",
    "-oConnectTimeout=5",
    "-oServerAliveInterval=10",
    "-oStrictHostKeyChecking=accept-new",
    f"-oUserKnownHostsFile={SECRETS / 'known_hosts'}",
)


def deploy(yes):
    check_prerequisites()
    prepare_ssh_key()
    create_root_ca()
    initialize_terraform()
    export_router_inventory()
    build_images()
    create_persistent_disks()
    provision_vms(yes)
    topology = export_topology()
    wait_for_router()
    wait_for_management_network()
    start_forgejo()
    start_crow_server()
    start_crow_agent()
    start_openbao()
    generate_talos_config(topology)
    setup_access()
    connect_forgejo_to_openbao()
    start_monitoring()
    with ssh_tunnel(topology):
        install_talos(topology)
        bootstrap_kubernetes(topology)
    install_cilium()
    install_argocd()
    install_external_secrets()
    install_data_operators()
    install_gateway()
    store_secrets()
    deploy_applications("alloy", "kube-state-metrics")
    setup_gitops_repository()
    deploy_applications("nginx")
    deploy_data_services()
    gitops_token = setup_gitops_bot()
    commit, image = setup_nginx_example(gitops_token)
    pull_request = verify_deployment_pr(commit, image)
    print(f"Lab ready. Connect with kubectl --kubeconfig {KUBECONFIG} get nodes")
    print(f"Merge to deploy nginx-example: {pull_request}")


def destroy(yes):
    print(
        "Destroying this lab deletes all lab VMs, disks, "
        "networks and temporary credentials. The root CA, Forgejo admin password, "
        "image cache and agents' home folders are kept."
    )
    if not yes and input("Type destroy to continue: ") != "destroy":
        raise SystemExit("Cancelled.")
    destroy_infrastructure()
    clean_local_files()
    print("Lab removed.")


# Command helpers


def run(*args, **options):
    return subprocess.run(args, check=True, text=True, **options)


def output(*args, **options):
    return run(*args, stdout=subprocess.PIPE, **options).stdout.strip()


def wait_for(description, *command):
    """Retry readiness probes only. Never repeat a destructive operation."""
    print(f"Waiting for {description}")
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        try:
            return output(*command, timeout=15, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as error:
            reason = error.stderr.strip()
        except subprocess.TimeoutExpired:
            reason = "probe timed out"
        time.sleep(5)
    raise RuntimeError(f"Timed out waiting for {description}: {reason}")


def require_tools(*tools):
    missing = [tool for tool in tools if not shutil.which(tool)]
    if missing:
        raise RuntimeError("Missing tools on PATH: " + ", ".join(missing))


# Host and libvirt


def check_no_libvirt_resources():
    """Check persistent and inactive objects too. Never delete by name alone."""
    require_tools("virsh")
    expected = {
        "list": set(VMS),
        "net-list": {"lab-wan", "lab-mgmt", "az-a", "az-b", "az-c"},
        "pool-list": {"k8s-lab"},
    }
    for command, names in expected.items():
        existing = output(*VIRSH, command, "--all", "--name").splitlines()
        conflicts = names.intersection(existing)
        if conflicts:
            raise RuntimeError(
                "Lab resources still present in libvirt: "
                + ", ".join(sorted(conflicts))
            )


def check_prerequisites():
    print("Checking deployment tools, local state and libvirt")
    require_tools(
        "terraform",
        "virsh",
        "ip",
        "dig",
        "nix",
        "ssh",
        "ssh-keygen",
        "step",
        "curl",
        "talosctl",
        "jq",
        "kubectl",
        "helm",
    )
    existing = (
        STATE,
        BACKUP,
        TF / "errored.tfstate",
        GENERATED_KEY,
        APPLY_STARTED,
        KUBECONFIG,
        SECRETS / "controlplane.yaml",
        SECRETS / "worker.yaml",
        SECRETS / "talosconfig",
    )
    if any(path.exists() for path in existing):
        raise RuntimeError("Deploy requires a fresh lab. Existing lab state found.")
    if not KEY.exists() and (PUBLIC_KEY.exists() or KEY.with_suffix(".pub").exists()):
        raise RuntimeError(f"Found a public key but no matching private key at {KEY}")
    check_no_libvirt_resources()
    for route in json.loads(output("ip", "-j", "-4", "route")):
        if route.get("dst", "default") == "default":
            continue
        for subnet in SUBNETS:
            if ip_network(route["dst"]).overlaps(ip_network(subnet)):
                raise RuntimeError(f"Lab subnet {subnet} overlaps route {route['dst']}")


def prepare_ssh_key():
    print("Preparing lab SSH key")
    SECRETS.mkdir(exist_ok=True, mode=0o700)
    SECRETS.chmod(0o700)
    # Record ownership before writing so an interrupted keygen can be cleaned up.
    if not KEY.exists():
        GENERATED_KEY.write_text("pair")
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", KEY, "-C", "k8s-lab")
        KEY.with_suffix(".pub").replace(PUBLIC_KEY)
    elif not PUBLIC_KEY.exists():
        public_key = output("ssh-keygen", "-y", "-f", KEY)
        GENERATED_KEY.write_text("public")
        PUBLIC_KEY.write_text(public_key + "\n")


def create_root_ca():
    if ROOT_CA_KEY.exists():
        return
    print("Creating the root CA")
    create_certificate(
        "k8s-lab root CA", ROOT_CA, ROOT_CA_KEY, "87600h", "--profile", "root-ca"
    )


def create_certificate(subject, certificate, key, lifetime, *flags):
    run(
        "step",
        "certificate",
        "create",
        subject,
        certificate,
        key,
        "--not-after",
        lifetime,
        "--no-password",
        "--insecure",
        *flags,
    )


def initialize_terraform():
    print("Initializing Terraform")
    run(*TERRAFORM, "init", "-input=false", "-lockfile=readonly")


def export_router_inventory():
    print("Exporting node addresses for the router")
    # Terraform console prints the JSON document as a quoted string.
    quoted = output(
        *TERRAFORM, "console", "-no-color", input="jsonencode(local.router_inventory)\n"
    )
    inventory = json.loads(json.loads(quoted))
    if (
        len(inventory["dhcp_hosts"]) != len(NODES)
        or set(inventory["control_planes"]) != set(CONTROL_PLANES)
        or set(inventory["workers"]) != set(WORKERS)
    ):
        raise RuntimeError("Unexpected nodes in the Terraform inventory")
    ROUTER_INVENTORY.write_text(json.dumps(inventory, indent=2) + "\n")


def build_images():
    IMAGES.mkdir(exist_ok=True)
    shutil.copyfile(ROOT_CA, MANAGEMENT / "root-ca.crt")
    for name in IMAGE_NAMES:
        print(f"Building the {name} image")
        run(
            "nix",
            "build",
            f"path:{MANAGEMENT}#nixosConfigurations.{name}.config.system.build.images.qemu",
            "--out-link",
            IMAGES / name,
        )


def create_persistent_disks():
    for disk in (CACHE_DISK, AGENTS_DISK):
        if not disk.exists():
            print(f"Creating {disk.name}")
            disk.parent.mkdir(exist_ok=True)
            disk.touch()
            os.truncate(disk, 20 * 1024**3)


def provision_vms(yes):
    print("Provisioning libvirt networks, disks and VMs")
    APPLY_STARTED.touch()
    flags = ["-auto-approve", "-input=false"] if yes else []
    run(*TERRAFORM, "apply", *flags)
    running = output(*VIRSH, "list", "--state-running", "--name").splitlines()
    missing = set(VMS).difference(running)
    if missing:
        raise RuntimeError("VMs not running: " + ", ".join(sorted(missing)))


def export_topology():
    print("Exporting node topology")
    topology = json.loads(output(*TERRAFORM, "output", "-json", "node_topology"))
    if set(topology) != set(NODES):
        raise RuntimeError("Unexpected nodes in Terraform output")
    (TALOS / "topology.json").write_text(json.dumps(topology, indent=2) + "\n")
    return topology


def wait_for_router():
    wait_for(
        "router SSH, DHCP, Chrony and HAProxy",
        *SSH,
        f"root@{ROUTER_IP}",
        "systemctl is-active --quiet dnsmasq && "
        "systemctl is-active --quiet chronyd && "
        "systemctl is-active --quiet haproxy",
    )


def wait_for_management_network():
    # Bind to the host's address on br-lab-mgmt.
    address = wait_for(
        f"management DNS at {MANAGEMENT_DNS}",
        "dig",
        "-r",
        "-b",
        MANAGEMENT_HOST_IP,
        "+short",
        "+tries=1",
        f"@{MANAGEMENT_DNS}",
        "router.lab.test.",
        "A",
    )
    if address != ROUTER_IP:
        raise RuntimeError(
            f"Expected router.lab.test to resolve to {ROUTER_IP}, got {address!r}"
        )


# Forgejo


def start_forgejo():
    host = f"root@{GIT_IP}"
    wait_for("Forgejo VM SSH", *SSH, host, "true")
    run(
        *SSH,
        host,
        "umask 077 && cd /var/lib/forgejo && cat > tls.pem"
        " && chown forgejo:forgejo tls.pem && systemctl start forgejo",
        input=sign_certificate(GIT_NAME, GIT_IP),
    )
    wait_for("Forgejo", *forgejo_request("/api/healthz"))
    create_forgejo_admin(host)


def sign_certificate(*names):
    """Return the private key and certificate chain in one PEM document."""
    with tempfile.TemporaryDirectory(dir=SECRETS) as folder:
        certificate = Path(folder) / "tls.crt"
        key = Path(folder) / "tls.key"
        # browser.sh recognizes the root, so the server must send it too.
        create_certificate(
            names[0],
            certificate,
            key,
            "8760h",
            "--ca",
            ROOT_CA,
            "--ca-key",
            ROOT_CA_KEY,
            "--bundle",
            *(f"--san={name}" for name in names),
        )
        return key.read_text() + certificate.read_text()


def forgejo_request(path, *flags):
    return (
        "curl",
        "--silent",
        "--show-error",
        "--fail",
        "--cacert",
        ROOT_CA,
        "--resolve",
        f"{GIT_NAME}:443:{GIT_IP}",
        *flags,
        f"https://{GIT_NAME}{path}",
    )


def forgejo_password():
    password = FORGEJO_PASSWORD.read_text().removesuffix("\n")
    if not password.strip() or "\n" in password:
        raise RuntimeError("Expected one non-empty line in .secrets/forgejo-admin-password")
    return password


def create_forgejo_admin(host):
    print(f"Creating Forgejo administrator {FORGEJO_ADMIN}")
    if not FORGEJO_PASSWORD.exists():
        FORGEJO_PASSWORD.write_text(secrets.token_urlsafe(24) + "\n")
    password = forgejo_password()
    run(
        *SSH,
        host,
        "IFS= read -r password && runuser -u forgejo -- forgejo"
        " --work-path /var/lib/forgejo"
        " --config /var/lib/forgejo/custom/conf/app.ini"
        f" admin user create --admin --username {FORGEJO_ADMIN}"
        f" --email {FORGEJO_ADMIN}@lab.test --must-change-password=false"
        ' --password "$password"',
        input=password + "\n",
    )
    key = {"title": "k8s-lab", "key": PUBLIC_KEY.read_text().strip()}
    forgejo_write("/api/v1/user/keys", key)


def forgejo_write(path, body, method="POST"):
    password = forgejo_password().replace("\\", "\\\\").replace('"', '\\"')
    # Keep the request body out of process arguments and command failure logs.
    payload = json.dumps(body)
    return output(
        *forgejo_request(path, "--request", method, "--config", "-"),
        input=f'user = "{FORGEJO_ADMIN}:{password}"\njson = {json.dumps(payload)}\n',
    )


@contextmanager
def forgejo_session():
    """Sign in to the Forgejo website and yield a curl command that stays signed in."""
    with tempfile.TemporaryDirectory(dir=SECRETS) as folder:
        cookies = Path(folder) / "cookies"
        session = (
            "curl",
            "-q",
            "-fsS",
            "--max-time",
            "60",
            "--proto",
            "=https",
            "--cacert",
            ROOT_CA,
            "--resolve",
            f"{GIT_NAME}:443:{GIT_IP}",
            "--resolve",
            f"{CI_NAME}:8443:{GIT_IP}",
            "--cookie",
            cookies,
            "--cookie-jar",
            cookies,
        )
        output(
            *session,
            "--data-binary",
            "@-",
            f"https://{GIT_NAME}/user/login",
            input=urlencode(
                {"user_name": FORGEJO_ADMIN, "password": forgejo_password()}
            ),
        )
        yield session


def create_forgejo_token(user, name, scopes, **options):
    result = forgejo_write(
        f"/api/v1/users/{user}/tokens", {"name": name, "scopes": scopes, **options}
    )
    token = json.loads(result).get("sha1")
    if not token:
        raise RuntimeError(f"Forgejo did not return the {name} token")
    return token


def create_repository(name):
    print(f"Creating the {name} repository in Forgejo")
    repo = forgejo_write(
        "/api/v1/user/repos", {"name": name, "default_branch": "master"}
    )
    return json.loads(repo)["id"]


def read_files(source, names):
    return {name: (source / name).read_bytes() for name in names}


def commit_files(api, contents, message):
    """Submit all files in one push and return the commit ID."""
    files = [
        {
            "operation": "create",
            "path": name,
            "content": base64.b64encode(content).decode(),
        }
        for name, content in contents.items()
    ]
    result = forgejo_write(
        f"{api}/contents", {"branch": "master", "message": message, "files": files}
    )
    return json.loads(result)["commit"]["sha"]


def protect_master(api):
    """Let only the administrator push and merge."""
    protection = {
        "rule_name": "master",
        "enable_push": True,
        "enable_push_whitelist": True,
        "push_whitelist_usernames": [FORGEJO_ADMIN],
        "enable_merge_whitelist": True,
        "merge_whitelist_usernames": [FORGEJO_ADMIN],
    }
    forgejo_write(f"{api}/branch_protections", protection)


# GitOps


def setup_gitops_repository():
    create_repository("gitops")
    contents = read_files(GITOPS, GITOPS_FILES)
    contents["kubeconfig.json"] = public_kubeconfig().encode()
    contents["root-ca.crt"] = ROOT_CA.read_bytes()
    commit_files(GITOPS_API, contents, "Deploy the public Nginx image")
    protect_master(GITOPS_API)


def public_kubeconfig():
    """Return the cluster's address and certificate without any credentials."""
    admin = json.loads(output(*KUBECTL, "config", "view", "--raw", "--output=json"))
    clusters = admin["clusters"]
    context = {"cluster": clusters[0]["name"], "user": "lab", "namespace": "nginx"}
    config = {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": clusters,
        "contexts": [{"name": "lab", "context": context}],
        "current-context": "lab",
    }
    return json.dumps(config, indent=2) + "\n"


def setup_gitops_bot():
    """Return a token that can only propose changes to the gitops repository."""
    print(f"Creating Forgejo account {GITOPS_BOT}")
    account = {
        "username": GITOPS_BOT,
        "email": f"{GITOPS_BOT}@lab.test",
        "password": secrets.token_urlsafe(24),
        "must_change_password": False,
    }
    forgejo_write("/api/v1/admin/users", account)
    forgejo_write(
        f"{GITOPS_API}/collaborators/{GITOPS_BOT}", {"permission": "write"}, "PUT"
    )
    return create_forgejo_token(
        GITOPS_BOT,
        "crow-nginx-example",
        ["write:repository"],
        repositories=[{"owner": FORGEJO_ADMIN, "name": "gitops"}],
    )


def verify_deployment_pr(commit, image):
    """Return the URL of the pull request that deploys the image."""
    print("Checking the deployment pull request")
    branch = f"nginx-example-{commit}"
    result = output(*forgejo_request(f"{GITOPS_API}/pulls/master/{branch}"))
    pull_request = json.loads(result)
    if pull_request["state"] != "open" or pull_request["user"]["login"] != GITOPS_BOT:
        raise RuntimeError(f"Expected an open pull request from {GITOPS_BOT}")
    manifest = output(
        *forgejo_request(f"{GITOPS_API}/raw/{NGINX_MANIFEST}?ref={branch}")
    )
    if f"image: {image}" not in manifest:
        raise RuntimeError(f"The deployment pull request does not use {image}")
    return pull_request["html_url"]


# Crow CI


def start_crow_server():
    print("Registering Crow CI with Forgejo")
    application = {
        "name": "Crow CI",
        "confidential_client": True,
        "redirect_uris": [f"{CI_URL}/authorize"],
    }
    oauth = json.loads(forgejo_write("/api/v1/user/applications/oauth2", application))
    if not oauth.get("client_id") or not oauth.get("client_secret"):
        raise RuntimeError("Forgejo did not return Crow OAuth credentials")

    host = f"root@{GIT_IP}"
    run(
        *SSH,
        host,
        "umask 077 && install -d -m 750 -g haproxy /var/lib/crow"
        " && cd /var/lib/crow && cat > tls.pem && chown haproxy:haproxy tls.pem"
        " && systemctl start haproxy",
        input=sign_certificate(CI_NAME, GIT_IP),
    )
    run(
        *SSH,
        host,
        "umask 077 && cat > /var/lib/crow/agent.env",
        input=f"CROW_AGENT_SECRET={secrets.token_hex(32)}\n",
    )
    run(
        *SSH,
        host,
        "umask 077 && cat > /var/lib/crow/server.env && systemctl start docker-crow-server",
        input=(
            f"CROW_FORGEJO_CLIENT={oauth['client_id']}\n"
            f"CROW_FORGEJO_SECRET={oauth['client_secret']}\n"
            f"CROW_GRPC_SECRET={secrets.token_hex(32)}\n"
        ),
    )
    wait_for(
        "Crow CI server",
        "curl",
        "--fail",
        "--silent",
        "--show-error",
        "--cacert",
        ROOT_CA,
        "--resolve",
        f"{CI_NAME}:8443:{GIT_IP}",
        f"{CI_URL}/readyz",
    )


def start_crow_agent():
    host = f"root@{GIT_IP}"
    run(*SSH, host, "systemctl start docker-crow-agent")
    wait_for("Crow CI agent", *SSH, host, "curl -fsS http://127.0.0.1:3000/healthz")


def enable_crow_repository(repo_id, crow_secrets):
    """Crow registers the webhook with the repository owner's Forgejo OAuth session."""
    print("Enabling nginx-example in Crow CI")
    git_url = f"https://{GIT_NAME}"
    with forgejo_session() as session:
        # Forgejo redirects straight back to Crow if consent was already given.
        destination = output(
            *session,
            "--location",
            "--output",
            "/dev/null",
            "--write-out",
            "%{url_effective}",
            f"{CI_URL}/authorize",
        )
        if destination.startswith(f"{git_url}/login/oauth/authorize?"):
            grant = dict(parse_qsl(urlsplit(destination).query))
            if grant.get("redirect_uri") != f"{CI_URL}/authorize":
                raise RuntimeError("Unexpected Crow OAuth redirect")
            output(
                *session,
                "--location",
                "--data-binary",
                "@-",
                f"{git_url}/login/oauth/grant",
                input=urlencode(grant | {"granted": "true"}),
            )

        config = output(*session, f"{CI_URL}/web-config.js")
        csrf = re.search(r'window\.CROW_CSRF = "([^"]+)";', config)
        if not csrf:
            raise RuntimeError("Crow sign-in through Forgejo failed")
        result = output(
            *session,
            "--request",
            "POST",
            "--header",
            "@-",
            f"{CI_URL}/api/v1/repos?forge_remote_id={repo_id}",
            input=f"X-CSRF-TOKEN: {csrf.group(1)}\n",
        )
        repo = json.loads(result)
        if not repo.get("active"):
            raise RuntimeError("Crow did not enable nginx-example")
        for secret in crow_secrets:
            add_crow_secret(session, csrf.group(1), repo["id"], secret)


def add_crow_secret(session, csrf, repo_id, secret):
    print(f"Adding {secret['name']} to Crow CI")
    output(
        *session,
        "--config",
        "-",
        f"{CI_URL}/api/v1/repos/{repo_id}/secrets",
        input=(
            f'header = "X-CSRF-TOKEN: {csrf}"\n'
            f"json = {json.dumps(json.dumps(secret))}\n"
        ),
    )


def crow_secret(name, value, image):
    return {"name": name, "value": value, "events": ["push"], "images": [image]}


def setup_nginx_example(gitops_token):
    """Return the first commit and the image that Crow published for it."""
    repo_id = create_repository("nginx-example")
    package_token = create_forgejo_token(
        FORGEJO_ADMIN, "crow-nginx-example", ["write:package"]
    )
    crow_secrets = (
        crow_secret(
            "forgejo_package_token", package_token, "localhost/nginx-publisher:1"
        ),
        crow_secret("gitops_token", gitops_token, "localhost/gitops-updater:1"),
    )
    enable_crow_repository(repo_id, crow_secrets)

    # The webhook has to exist before the first push.
    commit = commit_files(
        EXAMPLE_API,
        read_files(EXAMPLE, ("index.html", "Dockerfile", ".crow.yml")),
        "Serve the lab map with Nginx",
    )
    wait_for_example_ci(commit)
    return commit, verify_example_image(commit)


def wait_for_example_ci(commit):
    print("Waiting for the first nginx-example check in Forgejo")
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        path = f"{EXAMPLE_API}/commits/{commit}/status"
        response = output(*forgejo_request(path, "--max-time", "15"))
        for check in json.loads(response).get("statuses") or []:
            if not check["context"].startswith("ci/crow/push/"):
                continue
            if check["status"] == "success":
                return
            if check["status"] != "pending":
                raise RuntimeError(
                    f"nginx-example CI {check['status']}. Check {CI_URL}"
                )
        time.sleep(5)
    raise RuntimeError(f"Timed out waiting for nginx-example CI. Check {CI_URL}")


def verify_example_image(commit):
    print("Checking the published nginx-example image on lab-git")
    host = f"root@{GIT_IP}"
    image = f"{GIT_NAME}/{FORGEJO_ADMIN}/nginx-example"
    tag = shlex.quote(f"{image}:{commit}")
    run(*SSH, host, f"docker pull {tag}")
    metadata = json.loads(output(*SSH, host, f"docker image inspect {tag}"))[0]
    labels = metadata["Config"].get("Labels") or {}
    if labels.get("org.opencontainers.image.revision") != commit:
        raise RuntimeError("Published nginx-example image has the wrong revision")
    expected = re.compile(re.escape(image) + r"@sha256:[0-9a-f]{64}")
    digests = metadata.get("RepoDigests") or []
    ref = next((item for item in digests if expected.fullmatch(item)), None)
    if not ref:
        raise RuntimeError("Missing nginx-example registry digest")

    response = run(
        *SSH,
        host,
        f"docker run --rm --network none --entrypoint sh {ref}"
        " -ec 'nginx -t && nginx >/dev/null && curl -fsS --retry 5 --retry-connrefused http://127.0.0.1/'",
        stdout=subprocess.PIPE,
    )
    if response.stdout != (EXAMPLE / "index.html").read_text():
        raise RuntimeError("Published nginx-example image served an unexpected page")
    print(f"Verified {ref}")
    return ref


# OpenBao


def start_openbao():
    host = f"root@{IDENTITY_IP}"
    wait_for("identity VM SSH", *SSH, host, "true")
    run(
        *SSH,
        host,
        "umask 077 && cat > /var/lib/openbao.pem && systemctl start openbao",
        input=sign_certificate(SECRETS_NAME, IDENTITY_IP),
    )
    credentials = output(
        *SSH,
        host,
        f"bao operator init -address=https://{SECRETS_NAME}"
        " -recovery-shares=1 -recovery-threshold=1 -format=json",
    )
    OPENBAO_INIT.write_text(credentials + "\n")


def openbao(command, value=""):
    """Run a bao command as root on the identity VM."""
    token = json.loads(OPENBAO_INIT.read_text())["root_token"]
    return output(
        *SSH,
        f"root@{IDENTITY_IP}",
        "read -r VAULT_TOKEN && export VAULT_TOKEN"
        f" VAULT_ADDR=https://{SECRETS_NAME} && bao {command}",
        input=f"{token}\n{value}",
    )


def setup_access():
    create_repository("access")
    contents = read_files(ACCESS, ACCESS_FILES)
    contents["resources/openbao/kubernetes.pem"] = service_account_public_key().encode()
    commit_files(ACCESS_API, contents, "Define groups and their permissions")
    protect_master(ACCESS_API)
    forgejo_token = create_forgejo_token(
        FORGEJO_ADMIN,
        "access",
        ["write:admin", "write:organization", "write:repository", "write:user"],
    )
    openbao_token = json.loads(OPENBAO_INIT.read_text())["root_token"]
    print("Applying the access repository")
    run(
        *SSH,
        f"root@{IDENTITY_IP}",
        "umask 077 && cat > /var/lib/access.env && systemctl start access",
        input=f"GITEA_TOKEN={forgejo_token}\nVAULT_TOKEN={openbao_token}\n",
    )


def openbao_client(name):
    """Return the ID and secret that a website signs people in with."""
    return json.loads(openbao(f"read -format=json identity/oidc/client/{name}"))["data"]


def connect_forgejo_to_openbao():
    """Let people sign in to the Forgejo website with their OpenBao token."""
    print("Connecting Forgejo to OpenBao")
    client = openbao_client("forgejo")
    source = {
        "type": "6",
        "name": "OpenBao",
        "is_active": "on",
        "oauth2_provider": "openidConnect",
        "oauth2_key": client["client_id"],
        "oauth2_secret": client["client_secret"],
        "oauth2_scopes": "profile",
        "open_id_connect_auto_discovery_url": (
            f"https://{SECRETS_NAME}/v1/identity/oidc/provider/lab"
            "/.well-known/openid-configuration"
        ),
    }
    with forgejo_session() as session:
        destination = output(
            *session,
            "--output",
            "/dev/null",
            "--write-out",
            "%{redirect_url}",
            "--data-binary",
            "@-",
            f"https://{GIT_NAME}/admin/auths/new",
            input=urlencode(source),
        )
    if destination != f"https://{GIT_NAME}/admin/auths":
        raise RuntimeError("Forgejo did not accept OpenBao as a sign-in source")


def store_secrets():
    """Generate the passwords that applications read through External Secrets."""
    for path in (
        "apps/nginx/example",
        "services/storage/opensearch",
        "services/storage/postgres",
        "services/valkey/default",
        "services/valkey/sentinel",
    ):
        openbao(f"kv put -mount=secret {path} password=-", secrets.token_urlsafe(32))


# Monitoring


def start_monitoring():
    host = f"root@{MONITORING_IP}"
    for ip in (MONITORING_IP, AGENTS_IP):
        wait_for(f"SSH on {ip}", *SSH, f"root@{ip}", "true")
    print("Starting Alloy on the VMs")
    # Alloy can only write metrics and logs with this token.
    token = secrets.token_urlsafe(32)
    openbao("kv put -mount=secret apps/monitoring/alloy token=-", token)
    for ip in (ROUTER_IP, GIT_IP, IDENTITY_IP, MONITORING_IP, AGENTS_IP):
        run(
            *SSH,
            f"root@{ip}",
            "umask 077 && cat > /var/lib/alloy.env && systemctl start alloy",
            input=f"WRITE_TOKEN={token}\n",
        )
    print("Starting Grafana")
    GRAFANA_PASSWORD.write_text(secrets.token_urlsafe(24) + "\n")
    client = openbao_client("grafana")
    run(
        *SSH,
        host,
        "umask 077 && cat > /var/lib/monitoring.pem && systemctl start caddy",
        input=sign_certificate(*MONITORING_NAMES, MONITORING_IP),
    )
    run(
        *SSH,
        host,
        "umask 077 && cat > /var/lib/grafana.env && systemctl start grafana",
        input=f"ADMIN_PASSWORD={GRAFANA_PASSWORD.read_text()}"
        f"SECRET_KEY={secrets.token_urlsafe(32)}\n"
        f"OPENBAO_CLIENT_ID={client['client_id']}\n"
        f"OPENBAO_CLIENT_SECRET={client['client_secret']}\n",
    )


# Talos and Kubernetes


def loopback(ip):
    """Give each node a distinct local address for port 50000."""
    return "127." + ip.split(".", 1)[1]


def generate_talos_config(topology):
    print("Generating Talos credentials and machine configurations")
    endpoint = loopback(topology["cp-1"]["ip"])
    trusted_roots = output(
        "jq", "-Rsc", "-f", TALOS / "patches/trusted-roots.jq", ROOT_CA
    )
    run(
        "talosctl",
        "gen",
        "config",
        "k8s-lab",
        f"https://{ROUTER_IP}:6443",
        "--output",
        SECRETS,
        "--install-disk",
        "/dev/vda",
        "--config-patch",
        "@cluster/talos/patches/network.yaml",
        "--config-patch",
        "@cluster/talos/patches/registries.yaml",
        "--config-patch",
        trusted_roots,
        "--config-patch-worker",
        "@cluster/talos/patches/storage.yaml",
        "--config-patch-worker",
        "@cluster/talos/patches/sysctl.yaml",
        "--config-patch-control-plane",
        "@cluster/talos/patches/kube-proxy.yaml",
        "--config-patch-control-plane",
        "@cluster/talos/patches/authentication.yaml",
        "--config-patch-control-plane",
        f"machine: {{certSANs: [{endpoint}]}}",
    )


def service_account_public_key():
    """Return the key that verifies tokens signed by the cluster."""
    private_key = re.search(
        r" *-----BEGIN RSA PRIVATE KEY-----.*?-----END RSA PRIVATE KEY-----",
        (SECRETS / "controlplane.yaml").read_text(),
        re.DOTALL,
    )
    return output(
        "step", "crypto", "key", "public", "/dev/stdin", input=dedent(private_key[0])
    )


@contextmanager
def ssh_tunnel(topology):
    print("Forwarding Talos API ports through the router")
    forwards = []
    for node in topology.values():
        ip = node["ip"]
        forwards.extend(["-L", f"{loopback(ip)}:50000:{ip}:50000"])
    # The router signals that every bind succeeded. Closing stdin ends the
    # remote command, even if this process exits in the middle of an install.
    command = [
        *SSH,
        "-o",
        "ExitOnForwardFailure=yes",
        "-T",
        *forwards,
        f"root@{ROUTER_IP}",
        "echo ready && exec cat >/dev/null",
    ]
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as tunnel:
        if tunnel.stdout.readline() != b"ready\n":
            raise RuntimeError("Cannot open the Talos SSH tunnel")
        yield


def install_talos(topology):
    for name in NODES:
        address = loopback(topology[name]["ip"])
        size = wait_for(
            f"{name} in maintenance mode",
            "talosctl",
            "get",
            "disks",
            "vda",
            "--insecure",
            "-n",
            address,
            "-o",
            "jsonpath={.spec.size}",
        )
        if size != str(20 * 1024**3):
            raise RuntimeError(f"{name}: unexpected /dev/vda size {size!r}")
        role = "controlplane" if name in CONTROL_PLANES else "worker"
        patch = output(
            "jq",
            "-ce",
            "--arg",
            "node",
            name,
            "-f",
            TALOS / "patches/topology.jq",
            TALOS / "topology.json",
        )
        run(
            "talosctl",
            "apply-config",
            "--insecure",
            "-n",
            address,
            "-f",
            SECRETS / f"{role}.yaml",
            "--config-patch",
            patch,
        )


def bootstrap_blocker(first):
    """Return why cp-1 needs more time, or None when it can bootstrap."""

    def get(*resource):
        command = ("talosctl", "-n", first, "get", *resource, "-o", "json")
        result = output(*command, timeout=15, stderr=subprocess.PIPE)
        return json.loads(result) if result else {}

    # The authenticated API is already available before the installation reboot.
    install = get("unattendedinstallstatus", "unattended-install").get("spec", {})
    phase = install.get("phase", "pending")
    if phase == "failed":
        detail = install.get("error", "unknown error")
        raise RuntimeError(f"Talos installation failed on cp-1: {detail}")
    if phase != "installed":
        return f"installation is {phase}"
    if get("rebootrequest"):
        return "reboot pending"

    cri = get("services", "cri").get("spec", {})
    if not cri.get("running"):
        return "CRI is starting"
    if not cri.get("healthy"):
        return "CRI health check pending"
    return None


def bootstrap_etcd(first):
    # Talos rejects these requests before making any changes to etcd.
    retryable = (
        "code = FailedPrecondition desc = bootstrap is not available yet",
        "code = FailedPrecondition desc = time is not in sync yet",
    )
    command = ("talosctl", "-n", first, "bootstrap")
    deadline = time.monotonic() + 600
    reason = "Talos API unavailable"
    while time.monotonic() < deadline:
        try:
            reason = bootstrap_blocker(first)
        except subprocess.CalledProcessError as error:
            reason = (error.stderr or str(error)).strip()
        except subprocess.TimeoutExpired:
            reason = "Talos status query timed out"

        if reason is None:
            print("Bootstrapping etcd on cp-1")
            try:
                run(*command, timeout=30, stderr=subprocess.PIPE)
                return
            except subprocess.TimeoutExpired as error:
                raise RuntimeError(
                    "Bootstrap timed out on cp-1. Check etcd membership before retrying."
                ) from error
            except subprocess.CalledProcessError as error:
                reason = (error.stderr or str(error)).strip()
                if not reason.endswith(retryable):
                    raise RuntimeError(f"Bootstrap failed on cp-1: {reason}") from error

        print(f"Waiting to bootstrap cp-1: {reason}")
        time.sleep(5)
    raise RuntimeError(f"Timed out waiting to bootstrap cp-1: {reason}")


def bootstrap_kubernetes(topology):
    first = topology["cp-1"]["ip"]
    run("talosctl", "config", "endpoint", loopback(first))
    bootstrap_etcd(first)
    config = wait_for(
        "kubeconfig", "talosctl", "-n", first, "kubeconfig", "-", "--merge=false"
    )
    KUBECONFIG.write_text(config + "\n")
    wait_for("Kubernetes API", *KUBECTL, "get", "--raw=/readyz")


# Platform


def helm_install(release, chart, repo, namespace, values, *flags):
    print(f"Installing {chart}")
    run(
        "helm",
        "upgrade",
        "--install",
        release,
        chart,
        "--repo",
        repo,
        "--kubeconfig",
        KUBECONFIG,
        "-n",
        namespace,
        "-f",
        values,
        "--wait",
        "--timeout",
        "10m",
        *flags,
    )


def install_cilium():
    # Cilium enables its Gateway only if these definitions already exist.
    run(*KUBECTL, "apply", "--server-side", "-f", GATEWAY_API)
    helm_install(
        "cilium",
        "cilium",
        "https://helm.cilium.io/",
        "kube-system",
        "platform/cilium/values.yaml",
        "--version",
        "1.20.6",
    )
    run(
        *KUBECTL,
        "wait",
        "--for=create",
        "--for=condition=Ready",
        "--timeout=10m",
        *(f"node/{name}" for name in NODES),
    )
    run(*KUBECTL, "get", "nodes", "-L", "topology.kubernetes.io/zone")


def install_argocd():
    helm_install(
        "argocd",
        "argo-cd",
        "https://argoproj.github.io/argo-helm",
        "argocd",
        "platform/argocd/values.yaml",
        "--version",
        "10.20.15",
        "--create-namespace",
        "--set-file",
        rf"configs.tls.certificates.git\.lab\.test={ROOT_CA}",
        "--set-file",
        rf"configs.secret.extra.oidc\.rootCA={ROOT_CA}",
        "--set-string",
        rf"configs.secret.extra.oidc\.clientID={openbao_client('argocd')['client_id']}",
    )


def deploy_applications(*names):
    print(f"Deploying {', '.join(names)} through Argo CD")
    for name in names:
        run(*KUBECTL, "apply", "-f", f"platform/argocd/{name}.yaml")
    run(
        *KUBECTL,
        "-n",
        "argocd",
        "wait",
        *(f"application.argoproj.io/{name}" for name in names),
        "--for=jsonpath={.status.operationState.phase}=Succeeded",
        "--for=jsonpath={.status.sync.status}=Synced",
        "--for=jsonpath={.status.health.status}=Healthy",
        "--timeout=15m",
    )


def install_external_secrets():
    deploy_applications("external-secrets")
    run(
        *KUBECTL,
        "-n",
        "external-secrets",
        "create",
        "configmap",
        "root-ca",
        f"--from-file={ROOT_CA}",
    )
    run(*KUBECTL, "apply", "-f", "platform/external-secrets/store.yaml")


def install_data_operators():
    deploy_applications("openebs", "cert-manager", "cloudnative-pg")
    # These need cert-manager for their certificates.
    deploy_applications("barman-cloud", "opensearch-operator")
    run(*KUBECTL, "apply", "-f", "platform/openebs/storage-class.yaml")


def install_gateway():
    print("Installing the gateway")
    create_certificate(
        "k8s-lab gateway CA",
        GATEWAY_CA,
        GATEWAY_CA_KEY,
        "8760h",
        "--template",
        "platform/gateway/ca.tpl",
        "--ca",
        ROOT_CA,
        "--ca-key",
        ROOT_CA_KEY,
    )
    run(*KUBECTL, "apply", "-f", "platform/gateway")
    run(
        *KUBECTL,
        "-n",
        "gateway",
        "create",
        "secret",
        "tls",
        "gateway-ca",
        f"--cert={GATEWAY_CA}",
        f"--key={GATEWAY_CA_KEY}",
    )
    run(
        *KUBECTL,
        "-n",
        "gateway",
        "wait",
        "gateway/applications",
        "--for=condition=Programmed",
        "--timeout=5m",
    )


def deploy_data_services():
    # PostgreSQL makes its first backup as soon as it starts.
    deploy_applications("storage")
    deploy_applications("opensearch", "postgres", "valkey")


# Teardown


def destroy_infrastructure():
    if (TF / "errored.tfstate").exists():
        raise RuntimeError(
            "Recover errored.tfstate with Terraform before destroying the lab."
        )
    if STATE.exists():
        require_tools("terraform", "virsh")
        if not (TF / ".terraform/providers").is_dir():
            initialize_terraform()
        print("Removing Terraform-managed resources")
        run(*TERRAFORM, "destroy", "-auto-approve", "-input=false")
    # A failed apply can leave libvirt objects even if state was never saved.
    # Failures before apply need only local file cleanup.
    if any(
        path.exists()
        for path in (STATE, BACKUP, APPLY_STARTED, KUBECONFIG, TALOS / "topology.json")
    ):
        check_no_libvirt_resources()


def clean_local_files():
    print("Removing generated lab files")
    for name in (
        "controlplane.yaml",
        "worker.yaml",
        "talosconfig",
        "kubeconfig",
        GATEWAY_CA.name,
        GATEWAY_CA_KEY.name,
        GRAFANA_PASSWORD.name,
        "known_hosts",
        "known_hosts.old",
    ):
        (SECRETS / name).unlink(missing_ok=True)
    if GENERATED_KEY.exists():
        if GENERATED_KEY.read_text() == "pair":
            KEY.unlink(missing_ok=True)
            KEY.with_suffix(".pub").unlink(missing_ok=True)
        PUBLIC_KEY.unlink(missing_ok=True)
        GENERATED_KEY.unlink()
    ROUTER_INVENTORY.unlink(missing_ok=True)
    (MANAGEMENT / "root-ca.crt").unlink(missing_ok=True)
    (TALOS / "topology.json").unlink(missing_ok=True)
    for name in IMAGE_NAMES:
        if (IMAGES / name).is_symlink():
            (IMAGES / name).unlink()
    for directory in (TF / ".terraform", SECRETS / "browser"):
        if directory.exists():
            shutil.rmtree(directory)
    for path in (STATE, BACKUP, APPLY_STARTED, OPENBAO_INIT):
        path.unlink(missing_ok=True)
    for directory in (IMAGES, SECRETS):
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mode", choices=("deploy", "destroy"))
    parser.add_argument("--yes", action="store_true", help="skip confirmation")
    args = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)
    os.chdir(ROOT)
    os.umask(0o077)
    os.environ["TALOSCONFIG"] = str(SECRETS / "talosconfig")
    try:
        if SECRETS.is_symlink():
            raise RuntimeError("Use a local .secrets directory instead of a symlink.")
        if os.getenv("TF_WORKSPACE", "default") != "default" or os.getenv(
            "TF_DATA_DIR"
        ):
            raise RuntimeError(
                "Use the default Terraform workspace and data directory."
            )
        os.environ["TF_WORKSPACE"] = "default"
        # Keep deploy and destroy mutually exclusive across the whole sequence.
        with Path(__file__).open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.mode == "deploy":
                deploy(args.yes)
            else:
                destroy(args.yes)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"{args.mode} failed: {error}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("Cancelled.")


if __name__ == "__main__":
    main()
