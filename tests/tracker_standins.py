"""Stand-ins for the trackers the conformance suite runs against (tests/test_tracker_port.py): GitHub's REST and
GraphQL as the GitHub adapter calls them, a Jira site over HTTP, and a project's tracker commands. Each keeps its
state in memory (the commands one in a JSON file) and answers only what the adapters ask."""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from sfactory.tasks.port import NotFound, Refused

BASE = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)


class Clock:
    """Each change is one tick later (a minute: Jira's JQL compares to the minute)."""
    def __init__(self) -> None:
        self.n = 0

    def tick(self) -> dt.datetime:
        self.n += 1
        return BASE + dt.timedelta(minutes=self.n)


# ---- GitHub ----------------------------------------------------------------------------------------------------

class FakeGitHub:
    def __init__(self, repo: str = "o/r") -> None:
        self.repo = repo
        self.clock = Clock()
        self.issues: dict[int, dict[str, Any]] = {}
        self.milestones: dict[int, dict[str, Any]] = {}
        self.labels: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []

    def _stamp(self) -> str:
        return self.clock.tick().strftime("%Y-%m-%dT%H:%M:%SZ")

    def _by_id(self, issue_id: int) -> dict[str, Any]:
        return next(i for i in self.issues.values() if i["id"] == issue_id)

    def rest(self, method: str, path: str, body: Any) -> Any:
        self.calls.append((method, path))
        prefix = f"repos/{self.repo}/"
        assert path.startswith(prefix), path
        rest = path[len(prefix):].split("?")[0]
        body = dict(body or {})
        if rest == "milestones":
            if method == "GET":
                return self._page(list(self.milestones.values()), path)
            n = len(self.milestones) + 1
            self.milestones[n] = {"number": n, "title": body["title"], "state": "open", "due_on": None,
                                  "description": "", "html_url": f"https://github.com/{self.repo}/milestone/{n}"}
            return self.milestones[n]
        if rest == "labels":
            if method == "GET":
                return self._page(list(self.labels.values()), path)
            self.labels[body["name"]] = body
            return body
        if rest == "issues" and method == "POST":
            n = len(self.issues) + 1
            stamp = self._stamp()
            self.issues[n] = {"id": 1000 + n, "number": n, "title": body["title"], "body": body.get("body", ""),
                              "state": "OPEN", "stateReason": None, "labels": list(body.get("labels", [])),
                              "milestone": body.get("milestone"), "parent": None, "blocked_by": [],
                              "comments": [], "createdAt": stamp, "updatedAt": stamp, "closedAt": None}
            return {"number": n, "id": 1000 + n}
        m = re.fullmatch(r"issues/(\d+)(/.*)?", rest)
        assert m, rest
        issue = self.issues.get(int(m[1]))
        if issue is None:
            raise NotFound(f"HTTP 404: no issue {m[1]}")
        tail = m[2] or ""
        if tail == "" and method == "GET":
            return {"id": issue["id"], "number": issue["number"], "labels": [{"name": n} for n in issue["labels"]]}
        if tail == "" and method == "PATCH":
            for key in ("title", "body", "labels", "milestone"):
                if key in body:
                    issue[key] = body[key]
            if "state" in body:
                issue["state"] = body["state"].upper()
                issue["stateReason"] = (body.get("state_reason") or "").upper() or None
                issue["closedAt"] = self._stamp() if body["state"] == "closed" else None
        elif tail == "/sub_issues" and method == "POST":
            self._by_id(body["sub_issue_id"])["parent"] = issue["number"]
        elif tail == "/sub_issue" and method == "DELETE":
            self._by_id(body["sub_issue_id"])["parent"] = None
        elif tail == "/dependencies/blocked_by" and method == "POST":
            blocker = self._by_id(body["issue_id"])["number"]
            if blocker == issue["number"]:
                raise Refused("GitHub refused: an issue can't block itself")
            issue["blocked_by"].append(blocker)
        elif tail.startswith("/dependencies/blocked_by/") and method == "DELETE":
            issue["blocked_by"].remove(self._by_id(int(tail.rsplit("/", 1)[1]))["number"])
        else:
            raise AssertionError(f"unexpected {method} {path}")
        issue["updatedAt"] = self._stamp()
        return {}

    def comment(self, number: int, author: str, body: str) -> None:
        """Someone comments on the issue on GitHub (which moves its updatedAt)."""
        issue = self.issues[number]
        stamp = self._stamp()
        issue["comments"].append({"author": {"login": author}, "createdAt": stamp, "body": body})
        issue["updatedAt"] = stamp

    @staticmethod
    def _page(items: list[Any], path: str) -> list[Any]:
        """A REST list's page, as GitHub's per_page and page ask for it."""
        asked = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
        size, page = int(asked.get("per_page", ["30"])[0]), int(asked.get("page", ["1"])[0])
        return items[(page - 1) * size:page * size]

    def connection(self, i: dict[str, Any], name: str, after: str | None) -> dict[str, Any]:
        """One of an issue's lists, a page of two at a time (small pages, so paging is exercised)."""
        items = {"labels": [{"name": n} for n in i["labels"]], "blockedBy": [{"number": n} for n in i["blocked_by"]],
                 "assignees": [{"login": n} for n in i.get("assignees", [])], "comments": i["comments"],
                 "closedByPullRequestsReferences": i.get("prs", [])}[name]
        start = int(after or 0)
        return {"nodes": items[start:start + 2],
                "pageInfo": {"hasNextPage": start + 2 < len(items), "endCursor": str(start + 2)}}

    def node(self, i: dict[str, Any]) -> dict[str, Any]:
        milestone = self.milestones.get(i["milestone"]) if i["milestone"] else None
        return {"number": i["number"], "databaseId": i["id"], "title": i["title"], "body": i["body"], "state": i["state"],
                "stateReason": i["stateReason"], "url": f"https://github.com/{self.repo}/issues/{i['number']}",
                "createdAt": i["createdAt"], "updatedAt": i["updatedAt"], "closedAt": i["closedAt"],
                "labels": self.connection(i, "labels", None),
                "milestone": {"title": milestone["title"], "dueOn": None, "state": "OPEN"} if milestone else None,
                "parent": {"number": i["parent"]} if i["parent"] else None,
                "blockedBy": self.connection(i, "blockedBy", None), "assignees": self.connection(i, "assignees", None),
                "author": {"login": "someone"}, "comments": self.connection(i, "comments", None),
                "closedByPullRequestsReferences": self.connection(i, "closedByPullRequestsReferences", None)}

    def graphql(self, query: str, variables: Any) -> Any:
        if "number" in variables and variables.get("after"):  # the rest of one of an issue's lists
            issue = self.issues.get(variables["number"])
            name = re.search(r"issue\(number: \$number\) \{ (\w+)\(", query)[1]
            return {"repository": {"issue": {name: self.connection(issue, name, variables["after"])} if issue else None}}
        if "number" in variables:
            issue = self.issues.get(variables["number"])
            return {"repository": {"issue": self.node(issue) if issue else None}}
        since = variables.get("since") or ""
        found = sorted((i for i in self.issues.values() if i["updatedAt"] >= since), key=lambda i: i["updatedAt"])
        start = int(variables.get("after") or 0)
        page = found[start:start + 2]  # small pages, so paging is exercised
        more = start + 2 < len(found)
        return {"repository": {"issues": {"pageInfo": {"hasNextPage": more, "endCursor": str(start + 2)},
                                          "nodes": [self.node(i) for i in page]}}}


# ---- Jira --------------------------------------------------------------------------------------------------------

class FakeJira:
    # Approved comes first: a move to open that took any "new" status would land on it
    CATEGORIES = {"Approved": "new", "To Do": "new", "In Progress": "indeterminate", "Done": "done"}

    def __init__(self, project: str = "FO") -> None:
        self.project = project
        self.clock = Clock()
        self.issues: dict[str, dict[str, Any]] = {}
        self.links: dict[int, tuple[str, str]] = {}  # id -> (blocker, blocked)
        self.versions: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        self.busy: list[str] = []  # each answers one call with 429 and this Retry-After, as Jira's rate limit does

    def _stamp(self) -> str:
        return self.clock.tick().strftime("%Y-%m-%dT%H:%M:%S.000+0000")

    def comment(self, key: str, author: str, body: str) -> None:
        """Someone comments on the issue in Jira (which moves its updated)."""
        i = self.issues[key]
        stamp = self._stamp()
        i.setdefault("comments", []).append({"author": {"displayName": author}, "created": stamp, "body": {
            "type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": line}]}
                                                     for line in body.split("\n")]}})
        i["fields"]["updated"] = stamp

    def comments(self, key: str, start: int) -> dict[str, Any]:
        found = self.issues[key].get("comments", [])
        return {"comments": found[start:start + 2], "startAt": start, "maxResults": 2,  # small pages, to exercise paging
                "total": len(found)}

    def issue(self, key: str) -> dict[str, Any]:
        i = self.issues[key]
        f = dict(i["fields"])
        f["comment"] = self.comments(key, 0)
        f["issuelinks"] = [{"id": str(n), "type": {"name": "Blocks"}, "inwardIssue": {"key": a}}
                           for n, (a, b) in self.links.items() if b == key]
        f["status"] = {"name": i["status"], "statusCategory": {"key": self.CATEGORIES[i["status"]]}}
        return {"key": key, "fields": f}

    def handle(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        url = urllib.parse.urlparse(path)
        p, query = url.path, urllib.parse.parse_qs(url.query)
        with self.lock:
            if p == "/rest/api/3/search/jql":
                jql = query["jql"][0]
                since = re.search(r'updated >= "([^"]+)"', jql)
                cutoff = dt.datetime.strptime(since[1], "%Y/%m/%d %H:%M").replace(tzinfo=dt.timezone.utc) if since else None
                keys = [k for k, i in self.issues.items()
                        if cutoff is None or dt.datetime.strptime(i["fields"]["updated"], "%Y-%m-%dT%H:%M:%S.000+0000")
                        .replace(tzinfo=dt.timezone.utc) >= cutoff]
                return 200, {"issues": [self.issue(k) for k in keys], "isLast": True}
            m = re.fullmatch(r"/rest/api/3/issue/([A-Z]+-\d+)/comment", p)
            if m and method == "GET":
                return 200, self.comments(m[1], int(query.get("startAt", ["0"])[0]))
            m = re.fullmatch(r"/rest/api/3/issue(?:/([A-Z]+-\d+))?(/transitions)?", p)
            if m:
                key, transitions = m[1], m[2]
                if key and key not in self.issues:
                    return 404, {"errorMessages": ["Issue does not exist"]}
                if method == "POST" and not key:
                    n = len(self.issues) + 1
                    key = f"{self.project}-{n}"
                    stamp = self._stamp()
                    fields = body["fields"]
                    self.issues[key] = {"status": "To Do", "fields": {
                        "summary": fields["summary"], "description": fields.get("description"),
                        "issuetype": fields.get("issuetype"), "priority": fields.get("priority"),
                        "labels": fields.get("labels", []), "fixVersions": fields.get("fixVersions", []),
                        "parent": fields.get("parent"), "resolution": None, "created": stamp, "updated": stamp,
                        "resolutiondate": None}}
                    for v in fields.get("fixVersions", []):
                        if v["name"] not in [x["name"] for x in self.versions]:
                            self.versions.append({"name": v["name"]})
                    return 201, {"key": key}
                if transitions and method == "GET":
                    return 200, {"transitions": [{"id": str(n), "to": {"name": name, "statusCategory": {"key": cat}}}
                                                 for n, (name, cat) in enumerate(self.CATEGORIES.items(), 1)]}
                if transitions and method == "POST":
                    name = list(self.CATEGORIES)[int(body["transition"]["id"]) - 1]
                    i = self.issues[key]
                    i["status"] = name
                    done = name == "Done"
                    i["fields"]["resolution"] = (body.get("fields") or {}).get("resolution") if done else None
                    i["fields"]["resolutiondate"] = self._stamp() if done else None
                    i["fields"]["updated"] = self._stamp()
                    return 204, None
                if method == "PUT":
                    fields = body["fields"]
                    for name, value in fields.items():
                        self.issues[key]["fields"][name] = value
                        if name == "fixVersions":
                            for v in value:
                                if v["name"] not in [x["name"] for x in self.versions]:
                                    self.versions.append({"name": v["name"]})
                    self.issues[key]["fields"]["updated"] = self._stamp()
                    return 204, None
                return 200, self.issue(key)
            if p == "/rest/api/3/issueLink" and method == "POST":
                blocker, blocked = body["inwardIssue"]["key"], body["outwardIssue"]["key"]
                if blocker not in self.issues or blocked not in self.issues:
                    return 404, {"errorMessages": ["no such issue"]}
                self.links[len(self.links) + 1] = (blocker, blocked)
                self.issues[blocked]["fields"]["updated"] = self._stamp()
                return 201, None
            m = re.fullmatch(r"/rest/api/3/issueLink/(\d+)", p)
            if m and method == "DELETE":
                _, blocked = self.links.pop(int(m[1]))
                self.issues[blocked]["fields"]["updated"] = self._stamp()
                return 204, None
            if p == f"/rest/api/3/project/{self.project}/versions":
                return 200, self.versions
            if p == "/rest/api/3/version" and method == "POST":
                self.versions.append({"name": body["name"]})
                return 201, {"name": body["name"]}
        return 404, {"errorMessages": [f"no route {method} {p}"]}


def serve_jira(fake: FakeJira) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _go(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            if fake.busy:
                self.send_response(429)
                self.send_header("Retry-After", fake.busy.pop(0))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code, out = fake.handle(self.command, self.path, body)
            raw = json.dumps(out).encode() if out is not None else b""
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_PUT = do_DELETE = _go

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---- a project's tracker commands ------------------------------------------------------------------------------

COMMANDS_SCRIPT = r'''
import datetime, fcntl, json, os, sys, tempfile
op, path = sys.argv[1], sys.argv[2]
# one command at a time reads, changes and writes the file, as a tracker's server serializes its writes; each write
# replaces the file whole, so a reader meanwhile reads the one before it
lock = open(path + ".lock", "a")
fcntl.flock(lock, fcntl.LOCK_EX)
try:
    db = json.load(open(path))
except FileNotFoundError:
    db = {"tasks": {}, "log": [], "n": 0}
req = json.load(sys.stdin)
def save():
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)))
    with os.fdopen(fd, "w") as f:
        json.dump(db, f)
    os.replace(tmp, path)
def stamp():
    db["n"] += 1
    return (datetime.datetime(2026, 1, 1) + datetime.timedelta(minutes=db["n"])).strftime("%Y-%m-%dT%H:%M:%SZ")
def touch(t):
    t["updated"] = stamp(); db["log"].append(t["key"])
    if t["status"] in ("done", "dropped") and not t.get("closed"): t["closed"] = t["updated"]
    if t["status"] not in ("done", "dropped"): t["closed"] = ""
def known(keys):
    for k in keys:
        if k and k not in db["tasks"]:
            print("no task " + k, file=sys.stderr); sys.exit(1)
if op == "tasks":
    print(json.dumps(list(db["tasks"].values())))
elif op == "get":
    t = db["tasks"].get(req["key"])
    if t is None: print("no task", file=sys.stderr); sys.exit(4)
    print(json.dumps(t))
elif op == "create":
    d = req["draft"]; known([d.get("parent", "")] + d.get("blocked_by", []))
    key = "T-" + str(len(db["tasks"]) + 1)
    t = dict(d, key=key, url="https://tracker.example/" + key, closed="")
    t["created"] = stamp(); touch(t); db["tasks"][key] = t; save(); print(json.dumps(t))
elif op == "update":
    t = db["tasks"].get(req["key"])
    if t is None: print("no task", file=sys.stderr); sys.exit(4)
    c = req["change"]; known([c.get("parent", "")] + c.get("blocked_by", []))
    if req["key"] in c.get("blocked_by", []): print("can't block itself", file=sys.stderr); sys.exit(1)
    t.update(c); touch(t); save(); print(json.dumps(t))
elif op == "changes":
    start = int(req["since"] or 0)
    keys = list(dict.fromkeys(db["log"][start:]))
    print(json.dumps({"tasks": [db["tasks"][k] for k in keys], "cursor": str(len(db["log"]))}))
elif op == "buckets":
    names = sorted({t["bucket"] for t in db["tasks"].values() if t.get("bucket")} | set(db.get("buckets", [])))
    print(json.dumps([{"name": n} for n in names]))
elif op == "setup":
    have = set(db.get("buckets", [])); made = []
    for n in req["settings"]["order"]:
        if n not in have: have.add(n); made.append("bucket " + n)
    db["buckets"] = sorted(have); save(); print(json.dumps(made))
'''
