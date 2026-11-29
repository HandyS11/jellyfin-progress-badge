#!/usr/bin/env python3
"""Throwaway Jellyfin user with a known watch state, to check the badge in a real browser
without touching anyone's history. Needs an admin API key (JELLYFIN_API_KEY, or --key-from-db
NAME when run on the server). Standard library only.

    python3 tools/testuser.py create          # prints JSON: password + the badges to expect
    python3 tools/testuser.py play <itemId>   # mark one item played for the test user
    python3 tools/testuser.py unplay <itemId>
    python3 tools/testuser.py delete

`create` marks, for the test user only: 2 episodes of a 5-30 episode series (expect 2/N), a
whole second such series (expect ✓ N), 2 episodes of the largest series if it has 100+
episodes (expect 2/N, the native badge says 99+), and 1 movie of a 3+ movie collection.
"""
import argparse
import json
import os
import secrets
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_DB = "/var/lib/jellyfin/data/jellyfin.db"


def read_key(args):
    if args.key_from_db:
        con = sqlite3.connect("file:%s?mode=ro" % args.db, uri=True)
        try:
            row = con.execute("select AccessToken from ApiKeys where Name=?", (args.key_from_db,)).fetchone()
        finally:
            con.close()
        if not row:
            sys.exit("no API key named %r in %s" % (args.key_from_db, args.db))
        return row[0]
    return os.environ.get("JELLYFIN_API_KEY") or sys.exit("set JELLYFIN_API_KEY or use --key-from-db NAME")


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

    def items(self, uid, **q):
        return self.call("GET", "/Items", userId=uid, Recursive="true", EnableImages="false", **q)["Items"]


def find_user(api, name):
    return next((u for u in api.call("GET", "/Users") if u["Name"] == name), None)


def mark(api, uid, item_id, played=True):
    try:
        api.call("POST" if played else "DELETE", "/UserPlayedItems/" + item_id, userId=uid)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        api.call("POST" if played else "DELETE", "/Users/%s/PlayedItems/%s" % (uid, item_id))  # pre-10.9 route


def episodes(api, uid, series_id):
    return api.items(uid, ParentId=series_id, IncludeItemTypes="Episode", IsMissing="false",
                     SortBy="ParentIndexNumber,IndexNumber,SortName")


def create(api, name):
    if find_user(api, name):
        sys.exit(name + " already exists; run delete first")
    password = secrets.token_urlsafe(18)
    uid = api.call("POST", "/Users/New", {"Name": name, "Password": password})["Id"]
    policy = api.call("GET", "/Users/" + uid)["Policy"]
    if not policy.get("EnableAllFolders") or policy.get("IsAdministrator"):
        policy.update(EnableAllFolders=True, IsAdministrator=False)
        api.call("POST", "/Users/%s/Policy" % uid, policy)

    series = api.items(uid, IncludeItemTypes="Series", Fields="RecursiveItemCount", SortBy="SortName")
    small = [s for s in series if 5 <= (s.get("RecursiveItemCount") or 0) <= 30]
    if len(small) < 2:
        sys.exit("need at least two series with 5-30 episodes")
    partial, done = small[0], small[1]
    expect = []

    eps = episodes(api, uid, partial["Id"])
    for ep in eps[:2]:
        mark(api, uid, ep["Id"])
    expect.append({"name": partial["Name"], "type": "Series", "id": partial["Id"],
                   "badge": "2/%d" % partial["RecursiveItemCount"], "next_episode_id": eps[2]["Id"]})
    mark(api, uid, done["Id"])
    expect.append({"name": done["Name"], "type": "Series", "id": done["Id"], "badge": "✓ %d" % done["RecursiveItemCount"]})

    big = max(series, key=lambda s: s.get("RecursiveItemCount") or 0)
    if (big.get("RecursiveItemCount") or 0) >= 100:
        for ep in episodes(api, uid, big["Id"])[:2]:
            mark(api, uid, ep["Id"])
        expect.append({"name": big["Name"], "type": "Series", "id": big["Id"], "badge": "2/%d" % big["RecursiveItemCount"]})

    boxsets = api.items(uid, IncludeItemTypes="BoxSet", Fields="RecursiveItemCount", SortBy="SortName")
    boxset = next((b for b in boxsets if (b.get("RecursiveItemCount") or 0) >= 3), None)
    if boxset:
        movie = api.items(uid, ParentId=boxset["Id"], IncludeItemTypes="Movie", SortBy="SortName")[0]
        mark(api, uid, movie["Id"])
        expect.append({"name": boxset["Name"], "type": "BoxSet", "id": boxset["Id"], "badge": "1/%d" % boxset["RecursiveItemCount"]})

    for row in expect:  # read back through the API: the badge must agree with these numbers
        fresh = api.call("GET", "/Items", userId=uid, Ids=row["id"], Fields="RecursiveItemCount")["Items"][0]
        row["api"] = {"total": fresh.get("RecursiveItemCount"), "unplayed": (fresh.get("UserData") or {}).get("UnplayedItemCount")}
    print(json.dumps({"user": name, "password": password, "userId": uid, "expect": expect}, ensure_ascii=False, indent=1))


def main():
    p = argparse.ArgumentParser(description="Throwaway Jellyfin user for checking the progress badge.")
    p.add_argument("command", choices=["create", "play", "unplay", "delete"])
    p.add_argument("item", nargs="?", help="item id for play/unplay")
    p.add_argument("--user", default="pb-test", help="test user name (default: %(default)s)")
    p.add_argument("--url", default=os.environ.get("JELLYFIN_URL", "http://127.0.0.1:8096"))
    p.add_argument("--key-from-db", metavar="NAME", help="read the API key with this name from jellyfin.db")
    p.add_argument("--db", default=DEFAULT_DB)
    args = p.parse_args()
    if args.command in ("play", "unplay") and not args.item:
        p.error(args.command + " needs an item id")
    api = Jellyfin(args.url, read_key(args))

    if args.command == "create":
        create(api, args.user)
        return
    user = find_user(api, args.user)
    if args.command == "delete":
        if user:
            api.call("DELETE", "/Users/" + user["Id"])
        print("deleted" if user else "already absent", args.user, "| absent now:", find_user(api, args.user) is None)
        return
    if not user:
        sys.exit(args.user + " does not exist")
    mark(api, user["Id"], args.item, played=args.command == "play")
    print(args.command + "ed", args.item, "for", args.user)


if __name__ == "__main__":
    main()
