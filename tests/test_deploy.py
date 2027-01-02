"""Exercise deploy.py in disposable directories. All external commands are fakes."""

import base64
import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path
from unittest.mock import call, patch


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        script = root / "deploy.py"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "deploy.py", script)
        spec = importlib.util.spec_from_file_location("deploy", script)
        self.lab = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.lab)
        for directory in (self.lab.TF, self.lab.MANAGEMENT, self.lab.TALOS):
            directory.mkdir(parents=True)
        self.lab.EXAMPLE.mkdir()
        for name in ("index.html", "Dockerfile", ".crow.yml"):
            (self.lab.EXAMPLE / name).write_text(f"sample {name}\n")
        for name in self.lab.ACCESS_FILES:
            path = self.lab.ACCESS / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"sample {name}\n")
        manifest = self.lab.GITOPS / self.lab.NGINX_MANIFEST
        manifest.parent.mkdir(parents=True)
        manifest.write_text("image: docker.io/library/nginx:1.29-alpine\n")
        for name in ("access.yaml", "secrets.yaml"):
            (manifest.parent / name).write_text(f"sample {name}\n")

        self.commands = []
        self.inputs = []
        self.json_posts = defaultdict(list)
        self.missing = set()
        self.domains = []
        self.fail_apply = False
        self.oauth = {"client_id": "test-client", "client_secret": "test-oauth-secret"}
        self.crow_config = 'window.CROW_CSRF = "test-csrf";'
        self.openbao_client = {"client_id": "test-client-id", "client_secret": "test-openbao-secret"}
        self.source_redirect = "https://git.lab.test/admin/auths"
        self.ci_status = "success"
        self.tokens = {"lab-admin": "test-package-token", "gitops-bot": "test-gitops-token"}
        self.pull_request = {
            "state": "open",
            "user": {"login": "gitops-bot"},
            "html_url": "https://git.lab.test/lab-admin/gitops/pulls/1",
        }
        self.image_ref = "git.lab.test/lab-admin/nginx-example@sha256:" + "a" * 64
        self.proposed_image = self.image_ref
        self.image_revision = "abc123"
        self.served_page = (self.lab.EXAMPLE / "index.html").read_text()
        self.disk_size = 20 * 1024**3
        self.install = {"phase": "installed"}
        self.reboot_pending = False
        self.cri = {"running": True, "healthy": True}
        self.bootstrap_errors = []
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch("shutil.which", side_effect=lambda tool: tool not in self.missing))
        self.enterContext(patch("subprocess.run", side_effect=self.command))
        self.ssh = self.enterContext(patch("subprocess.Popen"))
        self.ssh.return_value.__enter__.return_value.stdout.readline.return_value = b"ready\n"

    def command(self, args, **kwargs):
        lab = self.lab
        self.commands.append(args)
        self.inputs.append(kwargs.get("input"))
        if args[0] == "curl" and "--config" in args:
            payload = kwargs["input"].splitlines()[1].removeprefix("json = ")
            self.json_posts[args[-1]].append(json.loads(json.loads(payload)))
        result = ""
        if args[0] == "virsh" and "list" in args:
            result = "\n".join(self.domains)
        elif args[0] == "ip":
            result = '[{"dst": "default"}]'
        elif args[0] == "dig":
            result = lab.ROUTER_IP
        elif args[0] == "curl" and args[-1].endswith("/user/applications/oauth2"):
            result = json.dumps(self.oauth)
        elif args[0] == "curl" and args[-1].endswith("/user/repos"):
            result = '{"id": 42}'
        elif args[0] == "curl" and args[-1].endswith("/authorize"):
            result = (
                "https://git.lab.test/login/oauth/authorize?client_id=test-client"
                "&state=test-state&redirect_uri=https%3A%2F%2Fci.lab.test%3A8443%2Fauthorize"
            )
        elif args[0] == "curl" and args[-1].endswith("/admin/auths/new"):
            result = self.source_redirect
        elif args[0] == "curl" and args[-1].endswith("/web-config.js"):
            result = self.crow_config
        elif args[0] == "curl" and args[-1].endswith("/repos?forge_remote_id=42"):
            result = '{"active": true, "id": 7}'
        elif args[0] == "curl" and args[-1].endswith("/tokens"):
            result = json.dumps({"sha1": self.tokens[args[-1].split("/")[-2]]})
        elif args[0] == "curl" and args[-1].endswith("/gitops/pulls/master/nginx-example-abc123"):
            result = json.dumps(self.pull_request)
        elif args[0] == "curl" and args[-1].endswith("/nginx.yaml?ref=nginx-example-abc123"):
            result = f"          image: {self.proposed_image}\n"
        elif args[0] == "curl" and args[-1].endswith("/contents"):
            result = '{"commit":{"sha":"abc123"}}'
        elif args[0] == "curl" and args[-1].endswith("/nginx-example/commits/abc123/status"):
            result = json.dumps({"statuses": [{"context": "ci/crow/push/test", "status": self.ci_status}]})
        elif args[0] == "ssh" and args[-1].startswith("docker image inspect "):
            labels = {"org.opencontainers.image.revision": self.image_revision}
            result = json.dumps([{"RepoDigests": [self.image_ref], "Config": {"Labels": labels}}])
        elif args[0] == "ssh" and args[-1].startswith("docker run "):
            result = self.served_page
        elif args[0] == "ssh" and args[-1].startswith("bao operator init "):
            result = '{"root_token": "test-root-token"}'
        elif args[0] == "ssh" and "identity/oidc/client/" in args[-1]:
            result = json.dumps({"data": self.openbao_client})
        elif args[0] == "ssh-keygen":
            if "-y" in args:
                result = "derived public key"
            else:
                lab.KEY.touch()
                lab.KEY.with_suffix(".pub").touch()
        elif args[:4] == ("step", "crypto", "key", "public"):
            result = "test-public-key"
        elif args[0] == "step":
            Path(args[4]).write_text(f"certificate {args[3]}\n")
            Path(args[5]).write_text(f"key {args[3]}\n")
        elif args[0] == "terraform":
            if args[2] == "init":
                (lab.TF / ".terraform/providers").mkdir(parents=True)
            elif args[2] == "console":
                inventory = {
                    "dhcp_hosts": list(lab.NODES),
                    "control_planes": dict.fromkeys(lab.CONTROL_PLANES),
                    "workers": dict.fromkeys(lab.WORKERS),
                }
                result = json.dumps(json.dumps(inventory))
            elif args[2] == "apply":
                lab.STATE.touch()
                if self.fail_apply:
                    self.domains = ["lab-router"]
                    raise subprocess.CalledProcessError(1, args)
                self.domains = list(lab.VMS)
            elif args[2] == "output":
                result = json.dumps(
                    {node: {"ip": f"192.168.101.{i}"} for i, node in enumerate(lab.NODES, 10)}
                )
            elif args[2] == "destroy":
                self.domains.clear()
                lab.BACKUP.touch()
        elif args[0] == "kubectl" and "view" in args:
            cluster = {"name": "k8s-lab", "cluster": {"server": "https://192.168.200.2:6443"}}
            result = json.dumps(
                {"clusters": [cluster], "users": [{"name": "admin", "user": "test-admin-key"}]}
            )
        elif args[0] == "jq" and args[-1] == lab.ROOT_CA:
            result = "trusted-roots-patch"
        elif args[0] == "nix":
            args[-1].symlink_to("/nonexistent-test-nix-output")
        elif args[:2] == ("talosctl", "gen"):
            for name in ("talosconfig", "controlplane.yaml", "worker.yaml"):
                (lab.SECRETS / name).touch()
            begin, end = (f"-----{edge} RSA PRIVATE KEY-----" for edge in ("BEGIN", "END"))
            (lab.SECRETS / "controlplane.yaml").write_text(
                f"    key: |\n        {begin}\n        test-signing-key\n        {end}\n"
            )
        elif args[:3] == ("talosctl", "get", "disks"):
            result = str(self.disk_size)
        elif args[:2] == ("talosctl", "-n") and args[3] == "get":
            resource = args[4:-2]
            if resource == ("unattendedinstallstatus", "unattended-install"):
                result = json.dumps({"spec": self.install})
            elif resource == ("rebootrequest",):
                result = '{"spec": {}}' if self.reboot_pending else ""
            elif resource == ("services", "cri"):
                result = json.dumps({"spec": self.cri})
            else:
                self.fail(f"Unexpected Talos resource: {resource}")
        elif args[0] == "talosctl" and "bootstrap" in args and self.bootstrap_errors:
            raise self.bootstrap_errors.pop(0)
        elif args[0] == "talosctl" and "kubeconfig" in args:
            result = "test-kubeconfig"
        return subprocess.CompletedProcess(args, 0, stdout=result)

    def assert_persistent_secrets(self, with_password=True):
        expected = {"root-ca.crt", "root-ca.key"}
        if with_password:
            expected.add("forgejo-admin-password")
        self.assertEqual({path.name for path in self.lab.SECRETS.iterdir()}, expected)

    def test_deploy_then_destroy_twice(self):
        lab = self.lab
        lab.deploy(yes=True)
        self.assertEqual(
            [cmd[3] for cmd in self.commands if cmd[0] == "helm"], ["cilium", "argocd"]
        )
        self.assertEqual(sum("apply-config" in cmd for cmd in self.commands), 9)
        self.assertEqual(
            [cmd for cmd in self.commands if "bootstrap" in cmd],
            [("talosctl", "-n", "192.168.101.10", "bootstrap")],
        )
        self.assertTrue(
            all(lab.KUBECONFIG in cmd for cmd in self.commands if cmd[0] in ("kubectl", "helm"))
        )
        self.assertEqual(self.ssh.call_args.args[0].count("-L"), 9)
        self.ssh.return_value.__exit__.assert_called_once()
        self.missing.update({"nix", "talosctl", "kubectl", "helm"})
        lab.destroy(yes=True)
        lab.destroy(yes=True)
        self.assertEqual(sum("destroy" in cmd for cmd in self.commands), 1)
        self.assert_persistent_secrets()
        self.assertEqual(list(lab.TF.iterdir()), [])

    def test_destroy_after_each_interrupted_step(self):
        lab = self.lab
        for step in (
            "check_prerequisites",
            "prepare_ssh_key",
            "create_root_ca",
            "initialize_terraform",
            "export_router_inventory",
            "build_images",
            "create_persistent_disks",
            "provision_vms",
            "export_topology",
            "wait_for_router",
            "wait_for_management_network",
            "start_forgejo",
            "start_crow_server",
            "start_crow_agent",
            "start_openbao",
            "generate_talos_config",
            "setup_access",
            "connect_forgejo_to_openbao",
            "start_monitoring",
            "install_talos",
            "bootstrap_kubernetes",
            "install_cilium",
            "install_argocd",
            "install_external_secrets",
            "install_data_operators",
            "install_gateway",
            "store_secrets",
            "setup_gitops_repository",
            "deploy_data_services",
            "setup_gitops_bot",
            "setup_nginx_example",
            "verify_deployment_pr",
        ):
            with self.subTest(step=step):
                original = getattr(lab, step)

                def interrupt(*args, original=original):
                    original(*args)
                    raise KeyboardInterrupt

                with (
                    patch.object(lab, step, side_effect=interrupt),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    lab.deploy(yes=True)
                had_password = lab.FORGEJO_PASSWORD.exists()
                lab.destroy(yes=True)
                if lab.ROOT_CA_KEY.exists():
                    self.assert_persistent_secrets(with_password=had_password)
                else:
                    self.assertFalse(lab.SECRETS.exists())
                for directory in (lab.TF, lab.MANAGEMENT, lab.TALOS):
                    self.assertEqual(list(directory.iterdir()), [])

    def test_root_ca_survives_destroy_and_is_reused(self):
        lab = self.lab
        for _ in range(2):
            lab.deploy(yes=True)
            (lab.SECRETS / "browser").mkdir()
            lab.destroy(yes=True)
            self.assert_persistent_secrets()
        subjects = [cmd[3] for cmd in self.commands if cmd[:2] == ("step", "certificate")]
        deployment = [
            lab.GIT_NAME,
            lab.CI_NAME,
            lab.SECRETS_NAME,
            lab.MONITORING_NAMES[0],
            "k8s-lab gateway CA",
        ]
        self.assertEqual(subjects, ["k8s-lab root CA"] + deployment * 2)

    def test_crow_registration_and_credentials(self):
        lab = self.lab
        lab.deploy(yes=True)
        self.assertEqual((lab.MANAGEMENT / "root-ca.crt").read_bytes(), lab.ROOT_CA.read_bytes())
        [application] = self.json_posts["https://git.lab.test/api/v1/user/applications/oauth2"]
        self.assertTrue(application["confidential_client"])
        self.assertEqual(application["redirect_uris"], ["https://ci.lab.test:8443/authorize"])
        self.assertIn(f"key {lab.CI_NAME}\ncertificate {lab.CI_NAME}\n", self.inputs)
        server = next(data for data in self.inputs if data and "CROW_FORGEJO_CLIENT=" in data)
        agent = next(data for data in self.inputs if data and "CROW_AGENT_SECRET=" in data)
        self.assertIn("CROW_FORGEJO_SECRET=test-oauth-secret\n", server)
        self.assertNotIn("test-oauth-secret", str(self.commands))
        self.assertNotIn(agent.strip().split("=")[1], str(self.commands))
        self.assertIn("systemctl start docker-crow-agent", [cmd[-1] for cmd in self.commands])

    def test_missing_oauth_secret_stops_before_crow_and_cleans_up(self):
        self.oauth.pop("client_secret")
        with self.assertRaisesRegex(RuntimeError, "OAuth credentials"):
            self.lab.deploy(yes=True)
        self.assertFalse(any("docker-crow" in str(cmd) for cmd in self.commands))
        self.lab.destroy(yes=True)
        self.assert_persistent_secrets()

    def test_example_is_enabled_before_first_push(self):
        lab = self.lab
        (lab.EXAMPLE / "private.txt").touch()
        lab.deploy(yes=True)
        urls = [cmd[-1] for cmd in self.commands if cmd[0] == "curl"]
        activate = f"{lab.CI_URL}/api/v1/repos?forge_remote_id=42"
        contents = (
            f"https://{lab.GIT_NAME}/api/v1/repos/lab-admin/nginx-example/contents"
        )
        self.assertLess(urls.index(activate), urls.index(contents))
        secret = f"{lab.CI_URL}/api/v1/repos/7/secrets"
        self.assertLess(urls.index(activate), urls.index(secret))
        self.assertLess(urls.index(secret), urls.index(contents))
        token = f"https://{lab.GIT_NAME}/api/v1/users/lab-admin/tokens"
        self.assertEqual(
            [post["scopes"] for post in self.json_posts[token]],
            [
                ["write:admin", "write:organization", "write:repository", "write:user"],
                ["write:package"],
            ],
        )
        self.assertEqual(
            self.json_posts[secret],
            [
                {
                    "name": "forgejo_package_token",
                    "value": "test-package-token",
                    "events": ["push"],
                    "images": ["localhost/nginx-publisher:1"],
                },
                {
                    "name": "gitops_token",
                    "value": "test-gitops-token",
                    "events": ["push"],
                    "images": ["localhost/gitops-updater:1"],
                },
            ],
        )
        for value in self.tokens.values():
            self.assertNotIn(value, str(self.commands))
        self.assertIn("X-CSRF-TOKEN: test-csrf\n", self.inputs)
        self.assertNotIn("test-csrf", str(self.commands))
        self.assertNotIn("test-state", str(self.commands))
        self.assertTrue(any(data and "granted=true" in data for data in self.inputs))
        [payload] = self.json_posts[contents]
        self.assertEqual(payload["branch"], "master")
        files = {f["path"]: base64.b64decode(f["content"]) for f in payload["files"]}
        self.assertEqual(set(files), {"index.html", "Dockerfile", ".crow.yml"})
        for name, data in files.items():
            self.assertEqual(data, (lab.EXAMPLE / name).read_bytes())

    def test_crow_sign_in_failure_stops_before_upload(self):
        self.crow_config = 'window.CROW_CSRF = "";'
        with self.assertRaisesRegex(RuntimeError, "Crow sign-in"):
            self.lab.deploy(yes=True)
        self.assertNotIn("nginx-example/contents", str(self.commands))
        self.lab.destroy(yes=True)
        self.assert_persistent_secrets()

    def test_failed_example_check_is_reported(self):
        self.ci_status = "failure"
        with self.assertRaisesRegex(RuntimeError, "nginx-example CI failure"):
            self.lab.deploy(yes=True)
        self.assertNotIn("docker pull", str(self.commands))
        self.lab.destroy(yes=True)
        self.assert_persistent_secrets()

    def test_missing_token_stops_before_first_push(self):
        for user in self.tokens:
            with self.subTest(user=user), patch.dict(self.tokens, {user: ""}):
                with self.assertRaisesRegex(RuntimeError, "did not return"):
                    self.lab.deploy(yes=True)
                self.assertNotIn("nginx-example/contents", str(self.commands))
                self.lab.destroy(yes=True)

    def test_delivery_repositories_are_independent_and_protected(self):
        lab = self.lab
        lab.deploy(yes=True)
        api = f"https://{lab.GIT_NAME}/api/v1"
        self.assertEqual(
            [repo["name"] for repo in self.json_posts[f"{api}/user/repos"]],
            ["access", "gitops", "nginx-example"],
        )
        self.assertFalse(any(cmd[0] == "git" for cmd in self.commands))
        gitops_files = (*lab.GITOPS_FILES, "kubeconfig.json", "root-ca.crt")
        access_files = (*lab.ACCESS_FILES, "resources/openbao/kubernetes.pem")
        for name, files in (("access", access_files), ("gitops", gitops_files)):
            [commit] = self.json_posts[f"{api}/repos/lab-admin/{name}/contents"]
            self.assertEqual([f["path"] for f in commit["files"]], list(files))
            [rule] = self.json_posts[f"{api}/repos/lab-admin/{name}/branch_protections"]
            self.assertEqual(rule["rule_name"], "master")
            for action in ("push", "merge"):
                self.assertTrue(rule[f"enable_{action}_whitelist"])
                self.assertEqual(rule[f"{action}_whitelist_usernames"], ["lab-admin"])

    def test_access_job_gets_its_tokens_only_through_stdin(self):
        self.tokens["lab-admin"] = "test-admin-token"
        self.lab.deploy(yes=True)
        self.assertIn(
            "GITEA_TOKEN=test-admin-token\nVAULT_TOKEN=test-root-token\n", self.inputs
        )
        for token in ("test-admin-token", "test-root-token"):
            self.assertNotIn(token, str(self.commands))

    def test_forgejo_gets_the_openbao_client_secret_only_through_stdin(self):
        self.lab.deploy(yes=True)
        self.assertIn("oauth2_secret=test-openbao-secret", str(self.inputs))
        self.assertNotIn("test-openbao-secret", str(self.commands))

    def test_argocd_gets_the_openbao_client_id(self):
        self.lab.deploy(yes=True)
        [install] = [cmd for cmd in self.commands if cmd[0] == "helm" and cmd[3] == "argocd"]
        self.assertIn(r"configs.secret.extra.oidc\.clientID=test-client-id", install)

    def test_monitoring_gets_its_secrets_only_through_stdin(self):
        lab = self.lab
        lab.deploy(yes=True)
        tokens = [data for data in self.inputs if data and data.startswith("WRITE_TOKEN=")]
        self.assertEqual(len(tokens), 5)
        self.assertEqual(len(set(tokens)), 1)
        password = lab.GRAFANA_PASSWORD.read_text()
        grafana = next(data for data in self.inputs if data and "ADMIN_PASSWORD=" in data)
        self.assertIn(f"ADMIN_PASSWORD={password}SECRET_KEY=", grafana)
        for secret in (tokens[0].strip().split("=")[1], password.strip()):
            self.assertNotIn(secret, str(self.commands))

    def test_refused_sign_in_source_stops_before_talos(self):
        self.source_redirect = ""
        with self.assertRaisesRegex(RuntimeError, "sign-in source"):
            self.lab.deploy(yes=True)
        self.ssh.assert_not_called()

    def test_access_gets_only_the_public_signing_key(self):
        self.lab.deploy(yes=True)
        [commit] = self.json_posts["https://git.lab.test/api/v1/repos/lab-admin/access/contents"]
        files = {f["path"]: base64.b64decode(f["content"]).decode() for f in commit["files"]}
        self.assertEqual(files["resources/openbao/kubernetes.pem"], "test-public-key")
        self.assertNotIn("test-signing-key", str(files) + str(self.commands))

    def test_published_kubeconfig_has_no_credentials(self):
        config = json.loads(self.lab.public_kubeconfig())
        self.assertEqual(config["clusters"][0]["name"], "k8s-lab")
        self.assertNotIn("users", config)
        self.assertNotIn("test-admin-key", str(config))

    def test_gitops_bot_reaches_only_the_gitops_repository(self):
        lab = self.lab
        lab.deploy(yes=True)
        api = f"https://{lab.GIT_NAME}/api/v1"
        [bot] = self.json_posts[f"{api}/admin/users"]
        self.assertNotIn(bot["password"], str(self.commands))
        access = f"{api}/repos/lab-admin/gitops/collaborators/gitops-bot"
        self.assertEqual(self.json_posts[access], [{"permission": "write"}])
        request = next(cmd for cmd in self.commands if cmd[-1] == access)
        self.assertEqual(request[request.index("--request") + 1], "PUT")
        [token] = self.json_posts[f"{api}/users/gitops-bot/tokens"]
        self.assertEqual(token["scopes"], ["write:repository"])
        self.assertEqual(token["repositories"], [{"owner": "lab-admin", "name": "gitops"}])

    def test_deployment_pull_request_is_verified(self):
        verify = self.lab.verify_deployment_pr
        self.assertEqual(verify("abc123", self.image_ref), self.pull_request["html_url"])
        self.proposed_image = "docker.io/library/nginx:1.29-alpine"
        with self.assertRaisesRegex(RuntimeError, "does not use"):
            verify("abc123", self.image_ref)
        self.pull_request["state"] = "closed"
        with self.assertRaisesRegex(RuntimeError, "open pull request"):
            verify("abc123", self.image_ref)

    def test_wrong_image_revision_stops_before_running_it(self):
        self.image_revision = "other"
        with self.assertRaisesRegex(RuntimeError, "wrong revision"):
            self.lab.verify_example_image("abc123")
        self.assertNotIn("docker run", str(self.commands))

    def test_published_image_must_serve_the_expected_page(self):
        self.served_page = "Welcome to nginx!"
        with self.assertRaisesRegex(RuntimeError, "unexpected page"):
            self.lab.deploy(yes=True)
        commands = [cmd[-1] for cmd in self.commands if cmd[0] == "ssh"]
        self.assertIn(
            "docker pull git.lab.test/lab-admin/nginx-example:abc123", commands
        )
        self.assertTrue(
            any("docker run --rm" in cmd and self.image_ref in cmd for cmd in commands)
        )

    def test_waits_for_crow_even_if_another_check_passes(self):
        responses = [
            '{"statuses": null}',
            '{"statuses": [{"context": "other", "status": "success"}]}',
            '{"statuses": [{"context": "ci/crow/push/test", "status": "pending"}]}',
            '{"statuses": [{"context": "ci/crow/push/test", "status": "success"}]}',
        ]
        with (
            patch.object(self.lab, "output", side_effect=responses),
            patch("time.sleep") as sleep,
        ):
            self.lab.wait_for_example_ci("abc123")
        self.assertEqual(sleep.call_count, 3)

    def test_forgejo_password_survives_destroy_and_is_reused(self):
        lab = self.lab
        lab.deploy(yes=True)
        password = lab.FORGEJO_PASSWORD.read_text()
        lab.destroy(yes=True)
        self.assertEqual(lab.FORGEJO_PASSWORD.read_text(), password)
        lab.deploy(yes=True)
        self.assertEqual(self.inputs.count(password), 2)

    def test_supplied_forgejo_password_is_preserved(self):
        lab = self.lab
        lab.SECRETS.mkdir()
        password = 'test "quoted" \\ password'
        lab.FORGEJO_PASSWORD.write_text(password)
        lab.deploy(yes=True)
        self.assertIn(password + "\n", self.inputs)
        expected = 'user = "lab-admin:test \\"quoted\\" \\\\ password"\n'
        self.assertTrue(any(data and data.startswith(expected) for data in self.inputs))
        lab.destroy(yes=True)
        self.assertEqual(lab.FORGEJO_PASSWORD.read_text(), password)

    def test_forgejo_gets_certificate_and_password_only_through_stdin(self):
        lab = self.lab
        lab.deploy(yes=True)
        password = lab.FORGEJO_PASSWORD.read_text().strip()
        self.assertFalse(any(password in str(arg) for cmd in self.commands for arg in cmd))
        self.assertIn(f"key {lab.GIT_NAME}\ncertificate {lab.GIT_NAME}\n", self.inputs)
        self.assertIn(password + "\n", self.inputs)

    def test_image_cache_and_agents_survive_redeploy(self):
        lab = self.lab
        lab.deploy(yes=True)
        for path in (lab.CACHE_DISK, lab.AGENTS_DISK):
            self.assertEqual(path.stat().st_size, 20 * 1024**3)
            with path.open("r+") as disk:
                disk.write("kept")
        lab.destroy(yes=True)
        lab.deploy(yes=True)
        for path in (lab.CACHE_DISK, lab.AGENTS_DISK):
            with path.open() as disk:
                self.assertEqual(disk.read(4), "kept")

    def test_talos_nodes_trust_root_ca(self):
        self.lab.deploy(yes=True)
        config = next(cmd for cmd in self.commands if cmd[:2] == ("talosctl", "gen"))
        self.assertEqual(config[config.index("trusted-roots-patch") - 1], "--config-patch")

    def test_missing_tools_fail_before_writes(self):
        self.missing.update({"virsh", "helm", "jq"})
        with self.assertRaisesRegex(RuntimeError, "virsh, jq, helm"):
            self.lab.deploy(yes=True)
        self.lab.destroy(yes=True)
        self.assertFalse(self.commands)

    def test_existing_vm_stops_deploy(self):
        self.domains.append("worker-1")
        with self.assertRaisesRegex(RuntimeError, "worker-1"):
            self.lab.deploy(yes=True)
        self.assertFalse(self.lab.SECRETS.exists())

    def test_destroy_after_partial_terraform_apply(self):
        lab = self.lab
        self.fail_apply = True
        with self.assertRaises(subprocess.CalledProcessError):
            lab.deploy(yes=True)
        self.assertEqual(self.domains, ["lab-router"])
        lab.destroy(yes=True)
        self.assertFalse(self.domains)
        self.assertFalse(lab.STATE.exists())
        self.assert_persistent_secrets(with_password=False)

    def test_tunnel_failure_stops_before_install(self):
        self.ssh.return_value.__enter__.return_value.stdout.readline.return_value = b""
        with self.assertRaisesRegex(RuntimeError, "tunnel"):
            self.lab.deploy(yes=True)
        self.ssh.return_value.__exit__.assert_called_once()
        self.assertFalse(any("apply-config" in cmd for cmd in self.commands))
        self.lab.destroy(yes=True)
        self.assert_persistent_secrets()

    def test_wrong_disk_closes_tunnel_without_installing(self):
        self.disk_size = 50 * 1024**3
        with self.assertRaisesRegex(RuntimeError, "/dev/vda"):
            self.lab.deploy(yes=True)
        self.ssh.return_value.__exit__.assert_called_once()
        self.assertFalse(any("apply-config" in cmd for cmd in self.commands))

    def test_bootstrap_waits_for_install_reboot_and_healthy_cri(self):
        self.install["phase"] = "installing"

        def next_stage():
            self.install["phase"] = "waiting-for-reboot"
            yield
            self.install["phase"] = "installed"
            self.reboot_pending = True
            yield
            self.reboot_pending = False
            self.cri["running"] = False
            yield
            self.cri.update(running=True, healthy=False)
            yield
            self.cri["healthy"] = True
            yield

        with patch("time.sleep", side_effect=next_stage()) as sleep:
            self.lab.bootstrap_etcd("192.168.101.10")
        self.assertEqual(sleep.call_count, 5)
        self.assertEqual([cmd[3] for cmd in self.commands if cmd[3] == "bootstrap"], ["bootstrap"])
        self.assertEqual(self.commands[-1], ("talosctl", "-n", "192.168.101.10", "bootstrap"))

    def test_failed_install_stops_before_bootstrap(self):
        self.install.update(phase="failed", error="install disk missing")
        with self.assertRaisesRegex(RuntimeError, "install disk missing"):
            self.lab.deploy(yes=True)
        self.assertFalse(any("bootstrap" in cmd for cmd in self.commands))
        self.ssh.return_value.__exit__.assert_called_once()

    def test_bootstrap_retries_only_until_accepted(self):
        for reason in ("bootstrap is not available yet", "time is not in sync yet"):
            message = f"error executing bootstrap: rpc error: code = FailedPrecondition desc = {reason}\n"
            self.bootstrap_errors.append(subprocess.CalledProcessError(1, "talosctl", stderr=message))
        with patch("time.sleep") as sleep:
            self.lab.deploy(yes=True)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(
            [cmd for cmd in self.commands if "bootstrap" in cmd],
            [("talosctl", "-n", "192.168.101.10", "bootstrap")] * 3,
        )
        self.assertEqual(self.lab.KUBECONFIG.read_text().strip(), "test-kubeconfig")

    def test_bootstrap_never_retries_other_errors_or_ambiguous_timeouts(self):
        for error, message in (
            (subprocess.CalledProcessError(1, "talosctl", stderr="code = AlreadyExists"), "AlreadyExists"),
            (subprocess.CalledProcessError(1, "talosctl", stderr="code = FailedPrecondition desc = wrong role"), "wrong role"),
            (subprocess.TimeoutExpired("talosctl", 30), "timed out"),
        ):
            with self.subTest(error=message):
                self.commands.clear()
                self.bootstrap_errors = [error]
                with patch("time.sleep") as sleep, self.assertRaisesRegex(RuntimeError, message):
                    self.lab.bootstrap_etcd("192.168.101.10")
                sleep.assert_not_called()
                self.assertEqual(sum("bootstrap" in cmd for cmd in self.commands), 1)

    def test_bootstrap_timeout_reports_last_status(self):
        self.install["phase"] = "installing"
        with patch("time.monotonic", side_effect=[0, 1, 601]), patch("time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "Timed out.*cp-1.*installing"):
                self.lab.bootstrap_etcd("192.168.101.10")
        self.assertFalse(any("bootstrap" in cmd for cmd in self.commands))

    def test_destroy_cancellation_and_failure_keep_state_and_keys(self):
        lab = self.lab
        lab.STATE.touch()
        lab.SECRETS.mkdir()
        lab.KEY.touch()
        with patch("builtins.input", return_value="no"), self.assertRaises(SystemExit):
            lab.destroy(yes=False)
        self.assertFalse(self.commands)
        with patch.object(
            lab, "run", side_effect=[None, subprocess.CalledProcessError(1, "terraform")]
        ) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                lab.destroy(yes=True)
            self.assertIn(
                call(*lab.TERRAFORM, "destroy", "-auto-approve", "-input=false"), run.call_args_list
            )
        self.assertTrue(lab.STATE.exists())
        self.assertTrue(lab.KEY.exists())

    def test_no_state_after_partial_apply_never_deletes_by_name(self):
        lab = self.lab
        lab.SECRETS.mkdir()
        lab.APPLY_STARTED.touch()
        self.domains.append("lab-router")
        with self.assertRaisesRegex(RuntimeError, "lab-router"):
            lab.destroy(yes=True)
        self.assertTrue(lab.APPLY_STARTED.exists())
        self.assertTrue(all("--all" in cmd for cmd in self.commands))

    def test_user_key_and_unrelated_files_survive(self):
        lab = self.lab
        lab.SECRETS.mkdir()
        lab.KEY.write_text("existing")
        lab.PUBLIC_KEY.write_text("existing public key")
        (lab.SECRETS / "unrelated").touch()
        (lab.TF / ".terraform.lock.hcl").touch()
        lab.deploy(yes=True)
        lab.destroy(yes=True)
        self.assertEqual(lab.KEY.read_text(), "existing")
        self.assertEqual(lab.PUBLIC_KEY.read_text(), "existing public key")
        self.assertTrue((lab.SECRETS / "unrelated").exists())
        self.assertTrue((lab.TF / ".terraform.lock.hcl").exists())

    def test_derived_public_key_is_cleaned_up(self):
        lab = self.lab
        lab.SECRETS.mkdir()
        lab.KEY.write_text("existing")
        lab.deploy(yes=True)
        self.assertEqual(lab.PUBLIC_KEY.read_text().strip(), "derived public key")
        lab.destroy(yes=True)
        self.assertEqual(lab.KEY.read_text(), "existing")
        self.assertFalse(lab.PUBLIC_KEY.exists())
