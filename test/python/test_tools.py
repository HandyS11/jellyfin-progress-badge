"""Tests for tools/ (deploy.py, testuser.py, jellyfin_api.py) against a small fake Jellyfin server.

    python3 -m unittest discover -s test/python
"""
import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir, os.pardir))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import deploy  # noqa: E402
import jellyfin_api  # noqa: E402
import testuser  # noqa: E402

KEY = "secret-key"
PLUGIN_PATH = "/Plugins/%s/Configuration" % deploy.PLUGIN_ID


class FakeJellyfin:
    """In-memory Jellyfin: plugin config, users, series/episodes, a collection, per-user played state."""

    def __init__(self):
        self.requests = []
        self.config = {"CustomJavaScripts": [{"Name": "Other", "Script": "x", "Enabled": True}], "PluginJavaScripts": []}
        self.drop_script_on_save = False  # simulates a server that doesn't store what was sent
        self.legacy_played_route = False  # pre-10.9 servers: /UserPlayedItems is a 404
        self.users = {}
        self.passwords = {}  # userId -> password sent at creation
        self.played = set()  # (userId, itemId)
        self.items = {}
        self.children = {}
        series = [("Alpha", 6), ("Beta", 5), ("Gamma", 120), ("Tiny", 2)]
        for name, count in series:
            sid = "s-" + name.lower()
            self.items[sid] = {"Id": sid, "Name": name, "Type": "Series"}
            self.children[sid] = []
            for n in range(1, count + 1):
                eid = "%s-e%03d" % (sid, n)
                self.items[eid] = {"Id": eid, "Name": "%s %d" % (name, n), "Type": "Episode"}
                self.children[sid].append(eid)
        self.items["b-saga"] = {"Id": "b-saga", "Name": "Saga", "Type": "BoxSet"}
        self.children["b-saga"] = []
        for n in range(1, 4):
            mid = "m%d" % n
            self.items[mid] = {"Id": mid, "Name": "Movie %d" % n, "Type": "Movie"}
            self.children["b-saga"].append(mid)

    def dto(self, item_id, uid):
        item = dict(self.items[item_id])
        kids = self.children.get(item_id)
        if kids is not None:
            unplayed = sum(1 for k in kids if (uid, k) not in self.played)
            item["RecursiveItemCount"] = len(kids)
            item["UserData"] = {"UnplayedItemCount": unplayed, "Played": unplayed == 0}
        else:
            item["UserData"] = {"Played": (uid, item_id) in self.played}
        return item

    def query_items(self, q):
        uid = q.get("userId", "")
        if "Ids" in q:
            ids = q["Ids"].split(",")
        elif "ParentId" in q:
            ids = list(self.children.get(q["ParentId"], []))
        else:
            ids = list(self.items)
        types = q.get("IncludeItemTypes")
        ids = [i for i in ids if i in self.items and (not types or self.items[i]["Type"] == types)]
        if q.get("SortBy", "").startswith("SortName") or "ParentIndexNumber" in q.get("SortBy", ""):
            ids.sort(key=lambda i: (self.items[i]["Type"] != "Episode", self.items[i]["Name"] if self.items[i]["Type"] != "Episode" else i))
        return {"Items": [self.dto(i, uid) for i in ids]}

    def set_played(self, uid, item_id, value):
        targets = self.children.get(item_id) or [item_id]
        for t in targets:
            (self.played.add if value else self.played.discard)((uid, t))

    def handle(self, method, path, query, body):  # noqa: C901 — a tiny router
        self.requests.append((method, path))
        if path == PLUGIN_PATH:
            if method == "GET":
                return 200, json.loads(json.dumps(self.config))
            self.config = body
            if self.drop_script_on_save:
                for s in self.config["CustomJavaScripts"]:
                    s["Script"] = ""
            return 204, None
        if path == "/Users" and method == "GET":
            return 200, list(self.users.values())
        if path == "/Users/New" and method == "POST":
            uid = "u%d" % (len(self.users) + 1)
            self.users[uid] = {"Id": uid, "Name": body["Name"], "Policy": {"EnableAllFolders": False, "IsAdministrator": False}}
            self.passwords[uid] = body["Password"]
            return 200, self.users[uid]
        if path.startswith("/Users/") and path.endswith("/Policy"):
            self.users[path.split("/")[2]]["Policy"] = body
            return 204, None
        if path.startswith("/Users/") and "/PlayedItems/" in path:
            _, _, uid, _, item_id = path.split("/")
            self.set_played(uid, item_id, method == "POST")
            return 200, {}
        if path.startswith("/Users/"):
            uid = path.split("/")[2]
            if method == "DELETE":
                self.users.pop(uid, None)
                return 204, None
            return 200, self.users[uid]
        if path.startswith("/UserPlayedItems/"):
            if self.legacy_played_route:
                return 404, {"error": "not found"}
            self.set_played(query["userId"], path.split("/")[2], method == "POST")
            return 200, {}
        if path == "/Items":
            return 200, self.query_items(query)
        return 404, {"error": path}


class Server:
    def __init__(self):
        self.fake = FakeJellyfin()
        fake = self.fake

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _serve(self, method):
                if 'Token="%s"' % KEY not in self.headers.get("Authorization", ""):
                    self.send_response(401)
                    self.end_headers()
                    return
                url = urllib.parse.urlsplit(self.path)
                query = dict(urllib.parse.parse_qsl(url.query))
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                status, payload = fake.handle(method, url.path, query, body)
                raw = json.dumps(payload).encode() if payload is not None else b""
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._serve("GET")

            def do_POST(self):
                self._serve("POST")

            def do_DELETE(self):
                self._serve("DELETE")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def run(module, *argv, key=KEY):
    """Runs module.main() with argv; returns stdout. SystemExit propagates."""
    out = io.StringIO()
    env = {"JELLYFIN_API_KEY": key} if key else {}
    with mock.patch.object(sys, "argv", [module.__name__] + list(argv)), \
            mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out):
        if not key:
            os.environ.pop("JELLYFIN_API_KEY", None)
        module.main()
    return out.getvalue()


class ServerTestCase(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.fake = self.server.fake
        self.tmp = tempfile.TemporaryDirectory()
        self.script = os.path.join(self.tmp.name, "progress-badge.js")
        with open(self.script, "w", encoding="utf-8") as f:
            f.write("(function () {\n  'use strict';\n})();\n")

    def tearDown(self):
        self.server.close()
        self.tmp.cleanup()

    def entry(self, name=deploy.DEFAULT_NAME):
        return next((s for s in self.fake.config["CustomJavaScripts"] if s["Name"] == name), None)


class DeployTests(ServerTestCase):
    def deploy(self, *extra):
        return run(deploy, "--url", self.server.url, "--script", self.script, *extra)

    def test_deploy_adds_entry_and_keeps_others(self):
        out = self.deploy()
        self.assertIn("deployed: Progress badge (watched/total), 2 custom script(s), verified", out)
        entry = self.entry()
        self.assertTrue(entry["Enabled"] and entry["RequiresAuthentication"])
        self.assertTrue(entry["Script"].endswith("})();\n"))
        self.assertEqual(self.entry("Other")["Script"], "x")
        backups = [f for f in os.listdir(self.tmp.name) if f.startswith("jsinjector-config.bak-")]
        self.assertEqual(len(backups), 1)

    def test_redeploy_replaces_the_same_entry(self):
        self.deploy()
        with open(self.script, "a", encoding="utf-8") as f:
            f.write("// v2\n})();\n")
        out = self.deploy()
        self.assertIn("2 custom script(s)", out)
        self.assertTrue(self.entry()["Script"].endswith("// v2\n})();\n"))

    def test_disable_keeps_the_script(self):
        self.deploy()
        out = self.deploy("--disable")
        self.assertIn("disabled:", out)
        self.assertFalse(self.entry()["Enabled"])
        self.assertTrue(self.entry()["Script"])

    def test_disable_without_entry_fails(self):
        with self.assertRaises(SystemExit) as cm:
            self.deploy("--disable")
        self.assertIn("nothing to disable", str(cm.exception))

    def test_truncated_script_is_refused_before_any_request(self):
        with open(self.script, "w", encoding="utf-8") as f:
            f.write("(function () {\n")
        with self.assertRaises(SystemExit) as cm:
            self.deploy()
        self.assertIn("looks truncated", str(cm.exception))
        self.assertEqual(self.fake.requests, [])

    def test_verify_failure_is_reported(self):
        self.fake.drop_script_on_save = True
        with self.assertRaises(SystemExit) as cm:
            self.deploy()
        self.assertIn("verify failed", str(cm.exception))

    def test_backup_dir_option(self):
        target = os.path.join(self.tmp.name, "backups")
        self.deploy("--backup-dir", target)
        self.assertEqual(len(os.listdir(target)), 1)

    def test_wrong_key_is_an_http_error(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            run(deploy, "--url", self.server.url, "--script", self.script, key="wrong")
        self.assertEqual(cm.exception.code, 401)

    def test_default_script_is_found_next_to_the_tool(self):
        self.assertEqual(deploy.default_script(), os.path.join(ROOT, "progress-badge.js"))


class KeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "jellyfin.db")
        con = sqlite3.connect(self.db)
        con.execute("create table ApiKeys (Id integer primary key, Name text, AccessToken text)")
        con.execute("insert into ApiKeys (Name, AccessToken) values ('deploy', 'db-key')")
        con.commit()
        con.close()

    def tearDown(self):
        self.tmp.cleanup()

    def args(self, name=None):
        return mock.Mock(key_from_db=name, db=self.db)

    def test_key_from_db(self):
        self.assertEqual(jellyfin_api.read_key(self.args("deploy")), "db-key")

    def test_missing_db_key_exits(self):
        args = self.args("nope")
        with self.assertRaises(SystemExit) as cm:
            jellyfin_api.read_key(args)
        self.assertIn("no API key named 'nope'", str(cm.exception))

    def test_key_from_env_or_exit(self):
        args = self.args()
        with mock.patch.dict(os.environ, {"JELLYFIN_API_KEY": "env-key"}):
            self.assertEqual(jellyfin_api.read_key(args), "env-key")
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit) as cm:
                jellyfin_api.read_key(args)
        self.assertIn("JELLYFIN_API_KEY", str(cm.exception))


class TestUserTests(ServerTestCase):
    PASSWORD = "pw-from-env"

    def cmd(self, *argv):
        with mock.patch.dict(os.environ, {"PB_TEST_PASSWORD": self.PASSWORD}):
            return run(testuser, *argv, "--url", self.server.url)

    @contextlib.contextmanager
    def no_env_password(self, tty, typed=""):
        """PB_TEST_PASSWORD unset, stdin a terminal or not, `typed` at the prompt. Yields the prompt mock."""
        with mock.patch.dict(os.environ), mock.patch("sys.stdin") as stdin, \
                mock.patch("getpass.getpass", return_value=typed) as prompt:
            os.environ.pop("PB_TEST_PASSWORD", None)
            stdin.isatty.return_value = tty
            yield prompt

    def test_create_marks_a_known_state_and_reports_it(self):
        out = self.cmd("create")
        report = json.loads(out)
        uid = report["userId"]
        self.assertEqual(self.fake.passwords[uid], self.PASSWORD)
        self.assertNotIn(self.PASSWORD, out)
        self.assertNotIn("password", report)
        self.assertTrue(self.fake.users[uid]["Policy"]["EnableAllFolders"])
        rows = {r["name"]: r for r in report["expect"]}
        self.assertEqual(rows["Alpha"]["badge"], "2/6")
        self.assertEqual(rows["Alpha"]["api"], {"total": 6, "unplayed": 4})
        self.assertEqual(rows["Alpha"]["next_episode_id"], "s-alpha-e003")
        self.assertEqual(rows["Beta"]["badge"], "✓ 5")
        self.assertEqual(rows["Beta"]["api"]["unplayed"], 0)
        self.assertEqual(rows["Gamma"]["badge"], "2/120")
        self.assertEqual(rows["Saga"]["badge"], "1/3")
        self.assertEqual(rows["Saga"]["api"], {"total": 3, "unplayed": 2})

    def test_create_asks_for_the_password_in_a_terminal(self):
        with self.no_env_password(tty=True, typed="typed-pw") as prompt:
            out = run(testuser, "create", "--url", self.server.url)
        prompt.assert_called_once()
        self.assertEqual(self.fake.passwords[json.loads(out)["userId"]], "typed-pw")
        self.assertNotIn("typed-pw", out)

    def test_create_without_a_password_fails_before_creating_the_user(self):
        for tty in (False, True):  # no terminal to ask in / nothing typed at the prompt
            with self.no_env_password(tty=tty) as prompt, self.assertRaises(SystemExit) as cm:
                run(testuser, "create", "--url", self.server.url)
            self.assertIn("PB_TEST_PASSWORD", str(cm.exception))
            self.assertEqual(prompt.called, tty)
        self.assertEqual(self.fake.users, {})

    def test_create_twice_fails(self):
        self.cmd("create")
        with self.assertRaises(SystemExit) as cm:
            self.cmd("create")
        self.assertIn("already exists", str(cm.exception))

    def test_play_unplay_and_legacy_route(self):
        uid = json.loads(self.cmd("create"))["userId"]
        self.assertIn("played s-alpha-e003", self.cmd("play", "s-alpha-e003"))
        self.assertIn((uid, "s-alpha-e003"), self.fake.played)
        self.fake.legacy_played_route = True
        self.assertIn("unplayed s-alpha-e003", self.cmd("unplay", "s-alpha-e003"))
        self.assertNotIn((uid, "s-alpha-e003"), self.fake.played)

    def test_play_needs_an_item_and_an_existing_user(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.cmd("play")
        with self.assertRaises(SystemExit) as cm:
            self.cmd("play", "s-alpha-e001")
        self.assertIn("does not exist", str(cm.exception))

    def test_delete(self):
        self.cmd("create")
        self.assertIn("deleted pb-test | absent now: True", self.cmd("delete"))
        self.assertIn("already absent pb-test", self.cmd("delete"))

    def test_create_needs_two_small_series(self):
        for sid in ("s-beta", "s-tiny"):
            self.fake.children.pop(sid)
            self.fake.items.pop(sid)
        with self.assertRaises(SystemExit) as cm:
            self.cmd("create")
        self.assertIn("two series", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
