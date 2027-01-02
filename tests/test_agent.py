"""Exercise agent.py and the launcher. Forgejo and the VM are fakes."""

import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, "path", [str(ROOT), *sys.path]):
        spec.loader.exec_module(module)
    return module


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.agent = load("agent", "agent.py")
        self.files = {"groups/developers.yaml": "- carol\n"}
        self.commits = []
        self.stored = {}
        self.vm = []
        self.enterContext(patch("builtins.print"))
        for name, fake in {
            "read_file": lambda api, path: (self.files.get(path), path in self.files or None),
            "forgejo_write": lambda path, body: self.commits.append(body["files"]),
            "publish_handbook": lambda: None,
            "wait_for": lambda *args: None,
            "on_vm": self.on_vm,
        }.items():
            self.enterContext(patch.object(self.agent, name, side_effect=fake))

    def on_vm(self, command, **options):
        self.vm.append((command, options.get("input")))
        if command.startswith("cat "):
            return json.dumps(self.stored)
        if command.startswith("[ -e"):
            return "found" if self.stored else ""
        return "ssh-ed25519 KEY"

    def add(self, token, *settings):
        with patch("sys.stdin", io.StringIO(token + "\n")):
            self.agent.add("bob", *settings)
        return json.loads(next(data for _, data in self.vm if data))

    def test_add_grants_access_and_keeps_the_token_out_of_commands(self):
        settings = self.add("secret-token", "developer", "codex", None)
        self.assertEqual(settings["token"], "secret-token")
        self.assertEqual(settings["provider"], "openai")
        self.assertNotIn("secret-token", str([command for command, _ in self.vm]))
        paths = {file["path"]: file["operation"] for file in self.commits[0]}
        self.assertEqual(
            paths, {"people/bob.pub": "create", "groups/developers.yaml": "update"}
        )

    def test_blank_token_keeps_the_stored_one_only_for_the_same_provider(self):
        self.stored = {"provider": "anthropic", "token": "old"}
        settings = self.add("", "developer", "pi", "anthropic/some-model")
        self.assertEqual(settings["token"], "old")
        with self.assertRaisesRegex(RuntimeError, "needs an LLM token for openai"):
            self.add("", "developer", "codex", None)

    def test_pi_needs_a_provider(self):
        for model in (None, "some-model"):
            with self.assertRaisesRegex(RuntimeError, "--model"):
                self.add("token", "developer", "pi", model)

    def test_add_never_replaces_the_key_of_someone_else(self):
        self.files["people/bob.pub"] = "ssh-ed25519 OTHER\n"
        with self.assertRaisesRegex(RuntimeError, "another key"):
            self.add("token", "developer", "codex", None)
        self.assertEqual(self.commits, [])

    def test_adding_again_changes_nothing_in_access(self):
        self.files = {
            "people/bob.pub": "ssh-ed25519 KEY developer\n",
            "groups/developers.yaml": "- bob\n",
        }
        self.add("token", "developer", "codex", None)
        self.assertEqual(self.commits, [])

    def test_remove_revokes_access_before_deleting_files(self):
        self.stored = {"provider": "openai"}
        self.files |= {"people/bob.pub": "ssh-ed25519 KEY\n", "groups/developers.yaml": "- bob\n"}
        self.agent.remove("bob", yes=True)
        person, group = self.commits[0]
        self.assertEqual((person["operation"], group["operation"]), ("delete", "update"))
        self.assertIn("rm -rf bob ", self.vm[-1][0])

    def test_remove_needs_an_existing_agent_and_confirmation(self):
        with self.assertRaisesRegex(RuntimeError, "no agent"):
            self.agent.remove("bob", yes=True)
        self.stored = {"provider": "openai"}
        with patch("builtins.input", return_value="no"), self.assertRaises(SystemExit):
            self.agent.remove("bob", yes=False)
        self.assertEqual(self.commits, [])


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.launcher = load("launcher", "infrastructure/management/launcher.py")
        self.issue = self.item("lab-admin", "text") | {
            "assignees": None,
            "title": "Task",
            "html_url": "https://git.lab.test/lab/tasks/issues/1",
        }
        self.timeline = []
        self.updated = "2027-01-01T10:00:00Z"
        self.thread = {
            "id": 7,
            "updated_at": self.updated,
            "subject": {"url": "https://git.lab.test/api/v1/repos/lab/tasks/issues/1"},
        }
        self.settings = {"name": "bob"}
        self.state = {}
        self.changes = []
        self.enterContext(patch.object(self.launcher, "forgejo", side_effect=self.forgejo))

    def item(self, user, body="", created="2027-01-01T09:00:00Z", **fields):
        return {"type": "comment", "user": {"login": user}, "body": body, "created_at": created} | fields

    def forgejo(self, path, method="GET", body=None):
        if method != "GET":
            self.changes.append((method, path))
        elif path.startswith("/notifications"):
            return {"updated_at": self.updated}
        elif "/timeline" in path:
            return self.timeline if path.endswith("page=1") else []
        elif "/reviews/" in path:
            return [self.item("lab-admin", "inline @bob")]
        else:
            return self.issue

    def reason(self, seen=None):
        return self.launcher.find_reason(self.thread, "bob", seen)[0]

    def test_reacts_only_to_assignments_mentions_and_review_requests(self):
        self.assertIsNone(self.reason())
        for text in ("@bob-2 look", "mail x@bob", "bob look"):
            self.timeline = [self.item("lab-admin", text)]
            self.assertIsNone(self.reason(), text)
        self.timeline = [self.item("lab-admin", "Hi @Bob, look")]
        self.assertIn("mentioned", self.reason())
        self.timeline = [self.item("lab-admin", type="review", review_id=3)]
        self.assertIn("mentioned", self.reason())
        request = {"type": "review_request", "assignee": {"login": "bob"}}
        self.timeline = [self.item("alice", removed_assignee=True, **request)]
        self.assertIsNone(self.reason())
        self.timeline = [self.item("alice", removed_assignee=False, **request)]
        self.assertIn("review", self.reason())
        self.issue["assignees"] = [{"login": "bob"}]
        self.assertIn("assigned", self.reason())

    def test_ignores_old_and_own_comments(self):
        self.timeline = [self.item("bob", "I am @bob")]
        self.assertIsNone(self.reason())
        self.timeline = [self.item("lab-admin", "@bob")]
        self.assertIsNone(self.reason(seen="2027-01-01T09:30:00Z"))
        self.assertIsNotNone(self.reason(seen="2027-01-01T08:30:00Z"))

    def handle(self, succeeds):
        self.issue["assignees"] = [{"login": "bob"}]
        with patch.object(self.launcher, "work", return_value=succeeds):
            self.launcher.handle(self.thread, self.settings, self.state)

    def test_reads_an_event_only_after_success(self):
        self.handle(succeeds=False)
        self.assertEqual(self.changes, [])
        self.handle(succeeds=True)
        self.assertEqual(self.changes, [("PATCH", "/notifications/threads/7")])

    def test_keeps_news_that_arrived_during_the_session(self):
        self.updated = "2027-01-01T10:05:00Z"
        self.handle(succeeds=True)
        self.assertEqual(self.changes, [])
        self.assertEqual(self.state["7"]["seen"], "2027-01-01T10:00:00Z")

    def test_asks_for_help_once_after_three_failures(self):
        for _ in range(3):
            self.handle(succeeds=False)
        self.assertEqual(
            self.changes,
            [("POST", "/repos/lab/tasks/issues/1/comments"), ("PATCH", "/notifications/threads/7")],
        )


if __name__ == "__main__":
    unittest.main()
