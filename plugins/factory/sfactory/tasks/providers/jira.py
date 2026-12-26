"""Jira (Cloud, REST API v3): a tracker adapter on the same port and suite as GitHub (backlog.md, sections 4 and 10).

    [tracker]
    kind = "jira"
    url = "https://example.atlassian.net"
    project = "FO"                     # the Jira project's key; a task's key is Jira's (FO-12)
    user_env = "JIRA_USER"             # the environment variables holding the account and its API token: never the
    token_env = "JIRA_TOKEN"           # values themselves in a file

    [tracker.map]
    kind = "issuetype"                 # or "label:kind:"
    priority = "label:priority:"       # or "priority" (Jira's own, named P0…P3)
    size = "label:size:"
    bucket = "fixVersion"
    approved = "status:Approved"       # the workflow status that is Approved · To do; none unless you name it
    dropped = "resolution:Won't Do"    # the resolution a dropped task closes with

Status comes from the status's category (To Do → open, In Progress → in_progress, Done → done, or dropped when its
resolution is the mapped one); a status change takes the issue's first transition into that category. The status
`approved` names, when it is not in the Done category, reads as approved, and no other change lands on it. The body is
plain text kept as Atlassian document paragraphs, and so is each comment's. Blocked-by is the "Blocks" link; parent is
Jira's parent.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from http import HTTPStatus
from pathlib import Path
from typing import Any, NoReturn

from ... import runner, tls
from ..model import Change, Draft, Task, change_problems, draft_problems
from ..port import Adapter, Bucket, NotFound, Option, Refused, TrackerError, register
from ..settings import TaskSettings

# approved is "": the project names it itself, and Tasks settings shows the empty row to fill. A default name would
# approve issues nobody approved.
DEFAULT_MAP = {"kind": "issuetype", "priority": "label:priority:", "size": "label:size:", "bucket": "fixVersion",
               "approved": "", "dropped": "resolution:Won't Do"}
VOCABULARY = {"kind": ("issuetype", "label:"), "priority": ("priority", "label:"), "size": ("label:",),
              "bucket": ("fixVersion",), "approved": ("status:",), "dropped": ("resolution:",)}
CATEGORY = {"new": "open", "indeterminate": "in_progress", "done": "done"}
FIELDS = "summary,description,status,resolution,issuetype,priority,labels,fixVersions,parent,issuelinks,created," \
         "updated,resolutiondate,assignee,reporter,comment"
MARKER = re.compile(r"\n*\[factory:moved-from (?P<old>[^\]]+)\]\s*$")


def text_of(doc: Any) -> str:
    """Plain text from an Atlassian document: paragraphs, one per line."""
    if not isinstance(doc, dict):
        return str(doc or "")
    def walk(node: Mapping[str, Any]) -> str:
        if node.get("type") == "text":
            return str(node.get("text", ""))
        inner = "".join(walk(n) for n in node.get("content", []))
        return inner + "\n" if node.get("type") in ("paragraph", "heading", "listItem") else inner
    return walk(doc).strip()


def doc_of(text: str) -> dict[str, Any]:
    paragraphs = [p for p in text.split("\n")]
    return {"type": "doc", "version": 1, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": p}] if p else []} for p in paragraphs]}


def _retry_after(e: urllib.error.HTTPError) -> float | None:
    """The seconds Jira's rate limit says to wait (429 with Retry-After in seconds); None for any other answer, and for
    a 429 that doesn't say: never a guess."""
    if e.code != HTTPStatus.TOO_MANY_REQUESTS:
        return None
    try:
        wait = float(e.headers.get("Retry-After") or "")
    except ValueError:
        return None
    return wait if wait >= 0 else None


class JiraTracker:
    kind = "jira"
    can = frozenset({"create", "update", "parent", "blocked_by", "changes", "setup"})
    pace = 0.0  # Jira says when to wait: a 429 with its Retry-After (`_call`)

    def __init__(self, settings: TaskSettings, root: Path) -> None:
        self.settings = settings
        self.map = {**DEFAULT_MAP, **settings.map}
        self.url = str(settings.tracker.get("url", "")).rstrip("/")
        self.project = str(settings.tracker.get("project", ""))

    def where(self) -> str:
        return f"Jira · {self.project or 'no project'}"

    def link(self) -> str:
        return f"{self.url}/jira/software/projects/{self.project}/issues" if self.url and self.project else ""

    def check(self) -> list[str]:
        t = self.settings.tracker
        local = re.match(r"http://(127\.0\.0\.1|localhost)(:\d+)?$", self.url)  # a stand-in on this machine
        problems = [] if self.url.startswith("https://") or local else ["[tracker] url: the Jira site, https://…"]
        problems += [] if re.fullmatch(r"[A-Z][A-Z0-9_]+", self.project) else ["[tracker] project: the project's key"]
        for key in ("user_env", "token_env"):
            if not isinstance(t.get(key), str) or not re.fullmatch(r"[A-Z_][A-Z0-9_]*", t[key]):
                problems.append(f"[tracker] {key}: the name of an environment variable (never the value)")
        problems += [f"[tracker] {k}: not a Jira setting" for k in sorted(set(t) - {"url", "project", "user_env",
                                                                                    "token_env"})]
        for key, where in self.settings.map.items():
            if key not in VOCABULARY:
                problems.append(f"[tracker.map] {key}: not a field Jira maps ({', '.join(VOCABULARY)})")
            elif not any(where == w or (w.endswith(":") and where.startswith(w) and len(where) > len(w))
                         for w in VOCABULARY[key]):
                problems.append(f"[tracker.map] {key}: one of {', '.join(VOCABULARY[key])}")
        return problems

    # ---- HTTP ---------------------------------------------------------------------------------------------------

    def _call(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:
        user = os.environ.get(str(self.settings.tracker.get("user_env", "")), "")
        token = os.environ.get(str(self.settings.tracker.get("token_env", "")), "")
        if not user or not token:
            raise TrackerError("Jira's account and token are not in the environment (user_env, token_env)")
        auth = base64.b64encode(f"{user}:{token}".encode()).decode()
        request = urllib.request.Request(
            f"{self.url}{path}", method=method, data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Basic {auth}", "Accept": "application/json",
                     "Content-Type": "application/json"})
        while True:
            try:
                with urllib.request.urlopen(request, timeout=runner.liveness_bound(), context=tls.context()) as response:  # noqa: S310
                    raw = response.read()
                break
            except urllib.error.HTTPError as e:
                wait = _retry_after(e)
                if wait is None:
                    self._refused(e, path)
                bound = runner.liveness_bound()  # one bad header never stalls a move: the bound is the longest wait
                print(f"Jira: rate limited (429); waiting {min(wait, bound):g}s as its Retry-After says ({wait:g}s)"
                      f"{f', at most the liveness bound ({bound:g}s)' if wait > bound else ''}", file=sys.stderr)
                time.sleep(min(wait, bound))
            except (urllib.error.URLError, OSError) as e:
                raise TrackerError(f"Jira could not be reached: {e}") from None
        return json.loads(raw) if raw.strip() else None

    @staticmethod
    def _refused(e: urllib.error.HTTPError, path: str) -> NoReturn:
        detail = e.read().decode(errors="replace")[:300]
        if e.code == HTTPStatus.NOT_FOUND:
            raise NotFound(f"Jira: not found ({path})") from None
        if e.code in (HTTPStatus.BAD_REQUEST, HTTPStatus.CONFLICT, HTTPStatus.UNPROCESSABLE_ENTITY):
            raise Refused(f"Jira refused: {detail}") from None
        raise TrackerError(f"Jira answered {e.code}: {detail}") from None

    # ---- reads --------------------------------------------------------------------------------------------------

    def _label(self, field: str) -> str:
        return self.map[field].removeprefix("label:") if self.map[field].startswith("label:") else ""

    def _approved(self) -> str:
        """The name of the workflow status that is approved, folded for comparing; "" when the project names none."""
        return self.map["approved"].removeprefix("status:").casefold()

    def _task(self, issue: Mapping[str, Any]) -> Task:
        f = issue["fields"]
        labels = list(f.get("labels") or [])
        used: set[str] = set()

        def from_label(field: str) -> str:
            prefix = self._label(field)
            for name in labels:
                if prefix and name.startswith(prefix) and len(name) > len(prefix):
                    used.add(name)
                    return name[len(prefix):]
            return ""

        category = ((f.get("status") or {}).get("statusCategory") or {}).get("key", "new")
        status = CATEGORY.get(category, "open")
        resolution = (f.get("resolution") or {}).get("name", "")
        if status == "done" and resolution == self.map["dropped"].removeprefix("resolution:"):
            status = "dropped"
        approved = self._approved()
        name = (f.get("status") or {}).get("name", "").casefold()
        if approved and name == approved and status in ("open", "in_progress"):
            status = "approved"
        kind = (f.get("issuetype") or {}).get("name", "").lower() if self.map["kind"] == "issuetype" else from_label("kind")
        priority = (f.get("priority") or {}).get("name", "") if self.map["priority"] == "priority" else from_label("priority")
        body = text_of(f.get("description"))
        marker = ""
        if found := MARKER.search(body):
            marker, body = found["old"].strip(), body[:found.start()]
        blocked = [link["inwardIssue"]["key"] for link in f.get("issuelinks") or []
                   if (link.get("type") or {}).get("name") == "Blocks" and "inwardIssue" in link]
        versions = f.get("fixVersions") or []
        extra: dict[str, Any] = {"status": (f.get("status") or {}).get("name", "")}
        if assignee := (f.get("assignee") or {}).get("displayName"):
            extra["assignee"] = assignee
        if reporter := (f.get("reporter") or {}).get("displayName"):
            extra["reporter"] = reporter
        if resolution:
            extra["resolution"] = resolution
        if other := [n for n in labels if n not in used]:
            extra["labels"] = other
        return Task(key=issue["key"], title=f.get("summary", ""), status=status, body=body.strip(), kind=kind,
                    bucket=versions[0]["name"] if versions else "", priority=priority, size=from_label("size"),
                    parent=(f.get("parent") or {}).get("key", ""), blocked_by=tuple(blocked),
                    url=f"{self.url}/browse/{issue['key']}", created=f.get("created", ""), updated=f.get("updated", ""),
                    closed=f.get("resolutiondate") or "", marker=marker, extra=extra,
                    comments=self._comments(issue["key"], f.get("comment") or {}))

    def _comments(self, key: str, page: Mapping[str, Any]) -> tuple[dict[str, str], ...]:
        """Every comment on the issue: the page the issue came with, then the rest from where Jira stopped."""
        found = list(page.get("comments") or [])
        while page.get("comments") and len(found) < int(page.get("total") or 0):
            page = self._call("GET", f"/rest/api/3/issue/{urllib.parse.quote(key)}/comment?startAt={len(found)}")
            found += page.get("comments") or []
        return tuple({"author": (c.get("author") or {}).get("displayName", ""), "at": c.get("created", ""),
                      "body": text_of(c.get("body"))} for c in found)

    def _search(self, jql: str) -> list[Task]:
        out, token = [], ""
        while True:
            # Jira's own page size: it pages by nextPageToken until isLast, so how many come at once is its to decide
            query = {"jql": jql, "fields": FIELDS, **({"nextPageToken": token} if token else {})}
            page = self._call("GET", "/rest/api/3/search/jql?" + urllib.parse.urlencode(query))
            out += [self._task(i) for i in page.get("issues", [])]
            token = page.get("nextPageToken") or ""
            if not token or page.get("isLast", True):
                return out

    def tasks(self) -> list[Task]:
        return self._search(f'project = "{self.project}" ORDER BY updated ASC')

    def changes(self, since: str) -> tuple[list[Task], str]:
        jql = f'project = "{self.project}"' + (f' AND updated >= "{since}"' if since else "") + " ORDER BY updated ASC"
        found = self._search(jql)
        # Jira's JQL takes minutes: the cursor is the latest update, to the minute (a rerun of that minute is a no-op)
        latest = max((t.updated for t in found), default="")
        return found, (latest[:16].replace("T", " ").replace("-", "/") if latest else since)

    def get(self, key: str) -> Task:
        return self._task(self._call("GET", f"/rest/api/3/issue/{urllib.parse.quote(key)}?fields={FIELDS}"))

    def buckets(self) -> list[Bucket]:
        return [Bucket(name=v["name"], due=v.get("releaseDate", ""), state="closed" if v.get("released") else "open",
                       description=v.get("description", ""))
                for v in self._call("GET", f"/rest/api/3/project/{self.project}/versions") or []]

    # ---- writes -------------------------------------------------------------------------------------------------

    def _fields(self, values: Mapping[str, Any], labels: list[str]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "title" in values:
            out["summary"] = values["title"]
        if "kind" in values and self.map["kind"] == "issuetype" and values["kind"]:
            out["issuetype"] = {"name": values["kind"].capitalize()}
        if "priority" in values and self.map["priority"] == "priority" and values["priority"]:
            out["priority"] = {"name": values["priority"]}
        if "bucket" in values:
            out["fixVersions"] = [{"name": values["bucket"]}] if values["bucket"] else []
        if "parent" in values:
            out["parent"] = {"key": values["parent"]} if values["parent"] else None
        changed = False
        for field in ("kind", "priority", "size"):
            prefix = self._label(field)
            if field in values and prefix:
                labels = [n for n in labels if not n.startswith(prefix)] + ([prefix + values[field]] if values[field] else [])
                changed = True
        if changed:
            out["labels"] = labels
        return out

    def _body(self, body: str, marker: str) -> dict[str, Any]:
        return doc_of(body + (f"\n\n[factory:moved-from {marker}]" if marker else ""))

    def _move(self, key: str, status: str) -> None:
        approved = self._approved()
        if status == "approved" and not approved:
            raise Refused(f"{key}: name the workflow status that means approved in [tracker.map] approved")
        transitions = self._call("GET", f"/rest/api/3/issue/{key}/transitions").get("transitions", [])
        if status == "approved":
            chosen = next((t for t in transitions if t["to"]["name"].casefold() == approved), None)
        else:
            category = {"open": "new", "in_progress": "indeterminate", "done": "done", "dropped": "done"}[status]
            chosen = next((t for t in transitions if t["to"]["statusCategory"]["key"] == category
                           and t["to"]["name"].casefold() != approved), None)
        if chosen is None:
            hint = " (check the status named in [tracker.map] approved)" if status == "approved" else ""
            raise Refused(f"{key}: no transition into {status} from where it is{hint}")
        body: dict[str, Any] = {"transition": {"id": chosen["id"]}}
        if status in ("done", "dropped"):
            resolution = "Done" if status == "done" else self.map["dropped"].removeprefix("resolution:")
            body["fields"] = {"resolution": {"name": resolution}}
        self._call("POST", f"/rest/api/3/issue/{key}/transitions", body)

    def _block(self, key: str, before: set[str], after: tuple[str, ...]) -> None:
        if before - set(after):
            issue = self._call("GET", f"/rest/api/3/issue/{key}?fields=issuelinks")
            for link in issue["fields"].get("issuelinks", []):
                if link.get("type", {}).get("name") == "Blocks" and link.get("inwardIssue", {}).get("key") in before - set(after):
                    self._call("DELETE", f"/rest/api/3/issueLink/{link['id']}")
        for blocker in [b for b in after if b not in before]:
            self._call("POST", "/rest/api/3/issueLink", {"type": {"name": "Blocks"}, "inwardIssue": {"key": blocker},
                                                          "outwardIssue": {"key": key}})

    def create(self, draft: Draft) -> Task:
        if problems := draft_problems(draft, self.settings.kind_ids or None):
            raise Refused("; ".join(problems))
        values = {k: v for k, v in draft.values().items() if v}
        fields = {"project": {"key": self.project}, "issuetype": {"name": "Task"},
                  "description": self._body(draft.body, draft.marker), **self._fields(values, [])}
        made = self._call("POST", "/rest/api/3/issue", {"fields": fields})
        key = made["key"]
        if draft.status != "open":
            self._move(key, draft.status)
        if draft.blocked_by:
            self._block(key, set(), draft.blocked_by)
        return self.get(key)

    def update(self, key: str, change: Change) -> Task:
        if problems := change_problems(change, self.settings.kind_ids or None):
            raise Refused("; ".join(problems))
        was = self.get(key)
        values = dict(change.values)
        if key in values.get("blocked_by", ()):
            raise Refused(f"{key} can't be blocked by itself")
        labels = list(self._call("GET", f"/rest/api/3/issue/{key}?fields=labels")["fields"].get("labels") or [])
        fields = self._fields(values, labels)
        if "body" in values:
            fields["description"] = self._body(values["body"], was.marker)
        if fields:
            self._call("PUT", f"/rest/api/3/issue/{key}", {"fields": fields})
        if "status" in values and values["status"] != was.status:
            self._move(key, values["status"])
        if "blocked_by" in values:
            self._block(key, set(was.blocked_by), tuple(values["blocked_by"]))
        return self.get(key)

    def setup(self) -> list[str]:
        """The plan's buckets as versions (labels need no making in Jira)."""
        if self.map["bucket"] != "fixVersion":
            return []
        have = {b.name for b in self.buckets()}
        made = []
        for name in [*self.settings.order, *self.settings.parked]:
            if name not in have:
                self._call("POST", "/rest/api/3/version", {"name": name, "project": self.project})
                made.append(f"version {name}")
        return made

    def reference(self, key: str, closing: bool) -> str:
        return key  # Jira links a PR by the key in its title or branch; it has no closing word


@register(Adapter("jira", "Jira", (
    Option("url", "Site", "https://your-site.atlassian.net"), Option("project", "Project key", "e.g. FO"),
    Option("user_env", "Account variable", "the environment variable holding the account's email"),
    Option("token_env", "Token variable", "the environment variable holding its API token")), DEFAULT_MAP,
    "kind: issuetype or label:<prefix>; priority: priority or label:<prefix>; size: label:<prefix>; bucket: "
    "fixVersion; dropped: resolution:<name>; approved: status:<name> (none by default)"))
def make(settings: TaskSettings, root: Path, project: str = "") -> JiraTracker:
    return JiraTracker(settings, root)
