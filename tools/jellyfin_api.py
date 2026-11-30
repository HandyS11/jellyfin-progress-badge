"""Shared by deploy.py and testuser.py: the admin API key, the connection options and a tiny
Jellyfin API client. Standard library only."""
import json
import os
import sqlite3
import sys
import urllib.parse
import urllib.request

DEFAULT_DB = "/var/lib/jellyfin/data/jellyfin.db"


def add_connection_args(parser):
    """--url, --key-from-db and --db: where the server is and how to get its API key."""
    parser.add_argument("--url", default=os.environ.get("JELLYFIN_URL", "http://127.0.0.1:8096"))
    parser.add_argument("--key-from-db", metavar="NAME", help="read the API key with this name from jellyfin.db")
    parser.add_argument("--db", default=DEFAULT_DB, help="jellyfin.db path for --key-from-db (default: %(default)s)")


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
