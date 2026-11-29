#!/usr/bin/env python3
"""Install, update or disable the progress badge in the JavaScript Injector plugin.

    JELLYFIN_API_KEY=... python3 tools/deploy.py --url http://jellyfin:8096            # install/update
    JELLYFIN_API_KEY=... python3 tools/deploy.py --url http://jellyfin:8096 --disable  # roll back

On the Jellyfin server itself the key can be read from the database instead of the environment:

    python3 tools/deploy.py --key-from-db "My API key name"

The injector config is backed up (JSON, next to the script unless --backup-dir is given) before
every write, then read back to check the stored script is byte-identical. Other scripts in the
injector are left untouched. The API key is never printed. Standard library only.
"""
import argparse
import datetime
import json
import os
import sqlite3
import sys
import urllib.parse
import urllib.request

PLUGIN_ID = "f5a34f7b-2e8a-4e6a-a722-3a216a81b374"  # JavaScript Injector
DEFAULT_NAME = "Progress badge (watched/total)"
DEFAULT_DB = "/var/lib/jellyfin/data/jellyfin.db"


def default_script():
    here = globals().get("__file__", "")
    candidate = os.path.join(os.path.dirname(os.path.abspath(here)), os.pardir, "progress-badge.js") if here else ""
    return os.path.normpath(candidate) if candidate and os.path.isfile(candidate) else None


def read_key(args):
    if args.key_from_db:
        con = sqlite3.connect("file:%s?mode=ro" % args.db, uri=True)
        try:
            row = con.execute("select AccessToken from ApiKeys where Name=?", (args.key_from_db,)).fetchone()
        finally:
            con.close()
        if not row:
            sys.exit("no API key named %r in %s (create one in Dashboard -> API Keys)" % (args.key_from_db, args.db))
        return row[0]
    key = os.environ.get("JELLYFIN_API_KEY")
    if not key:
        sys.exit("set JELLYFIN_API_KEY, or use --key-from-db NAME on the Jellyfin server")
    return key


class Jellyfin:
    def __init__(self, url, key):
        self.url, self.key = url.rstrip("/"), key

    def call(self, method, path, body=None, **params):
        url = self.url + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": 'MediaBrowser Token="%s"' % self.key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return json.loads(raw) if raw else None


def parse_args():
    p = argparse.ArgumentParser(description="Install/update/disable the progress badge in JavaScript Injector.")
    p.add_argument("--url", default=os.environ.get("JELLYFIN_URL", "http://127.0.0.1:8096"))
    p.add_argument("--script", default=default_script(), help="path to progress-badge.js")
    p.add_argument("--name", default=DEFAULT_NAME, help="injector entry name (default: %(default)s)")
    p.add_argument("--disable", action="store_true", help="keep the entry but switch it off")
    p.add_argument("--backup-dir", help="where to write the config backup (default: next to the script)")
    p.add_argument("--key-from-db", metavar="NAME", help="read the API key with this name from jellyfin.db")
    p.add_argument("--db", default=DEFAULT_DB, help="jellyfin.db path for --key-from-db (default: %(default)s)")
    args = p.parse_args()
    if not args.disable and not args.script:
        p.error("--script is required (progress-badge.js was not found next to this tool)")
    return args


def write_backup(config, args):
    backup_dir = args.backup_dir or (os.path.dirname(os.path.abspath(args.script)) if args.script else os.getcwd())
    os.makedirs(backup_dir, exist_ok=True)
    backup = os.path.join(backup_dir, "jsinjector-config.bak-%s.json" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    with open(backup, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=1)
    return backup


def read_source(script):
    with open(script, encoding="utf-8") as f:
        source = f.read()
    if not source.rstrip().endswith("})();"):
        sys.exit("refusing to deploy: %s looks truncated" % script)
    return source


def apply_change(scripts, args, source):
    """Upsert (or disable) the named entry in the injector's CustomJavaScripts list, in place."""
    entry = next((s for s in scripts if s.get("Name") == args.name), None)
    if args.disable:
        if not entry:
            sys.exit("nothing to disable: no entry named %r" % args.name)
        entry["Enabled"] = False
        return
    if not entry:
        entry = {"Name": args.name}
        scripts.append(entry)
    entry.update(Script=source, Enabled=True, RequiresAuthentication=True)


def stored_as_written(stored, args, source):
    if not stored:
        return False
    if args.disable:
        return stored.get("Enabled") is False
    return stored.get("Script") == source and stored.get("Enabled") is True and stored.get("RequiresAuthentication") is True


def main():
    args = parse_args()
    source = None if args.disable else read_source(args.script)
    api = Jellyfin(args.url, read_key(args))
    path = "/Plugins/%s/Configuration" % PLUGIN_ID
    config = api.call("GET", path)
    backup = write_backup(config, args)

    scripts = config.setdefault("CustomJavaScripts", [])
    apply_change(scripts, args, source)
    api.call("POST", path, config)

    stored = next((s for s in api.call("GET", path).get("CustomJavaScripts", []) if s.get("Name") == args.name), None)
    if not stored_as_written(stored, args, source):
        sys.exit("verify failed: the stored entry differs from what was written (backup: %s)" % backup)
    print("%s: %s, %d custom script(s), verified (backup %s)"
          % ("disabled" if args.disable else "deployed", args.name, len(scripts), backup))


if __name__ == "__main__":
    main()
