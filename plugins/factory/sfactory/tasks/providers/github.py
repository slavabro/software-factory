"""GitHub Issues, the first tracker adapter (docs/designs/backlog.md, section 4).

    key, title, body, url      the issue's number, title, body, URL
    open / done / dropped      open / closed as completed / closed as not planned
    in_progress                an open issue with the label the map names (`in_progress = "label:status:in-progress"`)
    approved                   an open issue with the label the map names (`approved = "label:status:approved"`)
    kind, priority, size       labels with the prefix the map names (`kind = "label:kind:"` → kind:feature)
    bucket                     the milestone (`bucket = "milestone"`); none is the inbox
    parent, blocked_by         sub-issues; blocked-by dependencies
    comments                   the issue's comments: author, time and text, every one
    changes                    issues updated since the cursor, one GraphQL query per 100
    closes on merge            "Closes #12" in a PR's body

Every other field GitHub returns that the model has no name for (assignees, author, other labels, the
milestone's due date) is kept in `extra`. Reads are GraphQL, writes REST, both through `gh` (its login is the
factory's), behind a transport a test replaces with a stand-in GitHub.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ... import gh as gh_mod
from ... import identity
from ..model import Change, Draft, Task, change_problems, draft_problems
from ..port import Adapter, Bucket, NotFound, Option, Refused, TrackerError, register
from ..settings import TaskSettings

MAP_KEYS = {"in_progress": ("label:",), "approved": ("label:",), "kind": ("label:",), "priority": ("label:",),
            "size": ("label:",), "bucket": ("milestone",)}
DEFAULT_MAP = {"in_progress": "label:status:in-progress", "approved": "label:status:approved", "kind": "label:kind:",
               "priority": "label:priority:", "size": "label:size:", "bucket": "milestone"}
MARKER = re.compile(r"\n*<!-- factory:moved-from (?P<old>[^ ]+) -->\s*$")
PAGE = 100  # source: GitHub's GraphQL gives at most 100 nodes of a connection a page
# An issue's lists, each read whole: the page it comes with, then the rest a page at a time (`_whole`).
# name -> (its arguments, the fields of each node)
CONNECTIONS = {"labels": ("", "name"), "blockedBy": ("", "number"), "assignees": ("", "login"),
               "comments": ("", "author { login } createdAt body"),
               "closedByPullRequestsReferences": ("includeClosedPrs: true", "number url state title")}


def _connection(name: str, after: bool) -> str:
    args, fields = CONNECTIONS[name]
    given = ", ".join(x for x in (f"first: {PAGE}", "after: $after" if after else "", args) if x)
    return f"{name}({given}) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {fields} }} }}"


FIELDS = """number databaseId title body state stateReason url createdAt updatedAt closedAt
milestone { title dueOn state } parent { number } author { login } """ + " ".join(
    _connection(name, after=False) for name in CONNECTIONS)
LIST = """query($owner: String!, $name: String!, $after: String, $since: DateTime) {
  repository(owner: $owner, name: $name) {
    issues(first: %d, after: $after, states: [OPEN, CLOSED], filterBy: {since: $since},
           orderBy: {field: UPDATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes { %s }
    }
  }
}""" % (PAGE, FIELDS)
ONE = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { issue(number: $number) { %s } }
}""" % FIELDS
MORE = {name: """query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) { issue(number: $number) { %s } }
}""" % _connection(name, after=True) for name in CONNECTIONS}
LABEL_COLOURS = {"kind": "1d76db", "priority": "b60205", "size": "c5def5", "in_progress": "fbca04",
                 "approved": "5319e7"}
STAGE_LABELS = ("in_progress", "approved")  # the statuses a label keeps, the one that wins first

# (method, path, body) → the response's JSON; raises TrackerError (NotFound for a 404)
Rest = Callable[[str, str, Mapping[str, Any] | None], Any]
Graphql = Callable[[str, Mapping[str, Any]], Any]


def gh_transport(gh: str = "gh") -> tuple[Rest, Graphql]:
    """REST and GraphQL through the `gh` CLI."""
    def call(args: list[str], body: Mapping[str, Any] | None) -> Any:
        try:
            done = gh_mod.call(None, "api", *args, *(["--input", "-"] if body is not None else []), gh=gh,
                               stdin=json.dumps(body) if body is not None else None)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise TrackerError(f"GitHub could not be reached: {e}") from None
        if done.returncode:
            text = (done.stderr or done.stdout).strip()
            if "HTTP 404" in text or "Not Found" in text:
                raise NotFound(text.splitlines()[-1] if text else "not found")
            raise TrackerError(f"GitHub refused: {text.splitlines()[-1] if text else 'no reason given'}")
        return json.loads(done.stdout) if done.stdout.strip() else None

    def rest(method: str, path: str, body: Mapping[str, Any] | None) -> Any:
        return call(["-X", method, path, "-H", "X-GitHub-Api-Version: 2022-11-28"], body)

    def graphql(query: str, variables: Mapping[str, Any]) -> Any:
        got = call(["graphql"], {"query": query, "variables": dict(variables)})
        if got.get("errors"):
            raise TrackerError("GitHub refused: " + "; ".join(e.get("message", "") for e in got["errors"]))
        return got["data"]

    return rest, graphql


class GitHubTracker:
    kind = "github"
    can = frozenset({"create", "update", "parent", "blocked_by", "changes", "closes_on_merge", "setup"})
    # many writes in a row wait a second between each, or GitHub's secondary rate limit refuses them
    # source: docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api ("wait at least one
    # second between each request" that creates or changes content)
    pace = 1.0

    def __init__(self, settings: TaskSettings, root: Path, transport: tuple[Rest, Graphql] | None = None,
                 project: str = "") -> None:
        self.settings = settings
        self.map = {**DEFAULT_MAP, **settings.map}
        repo = str(settings.tracker.get("repo", "") or "")
        if not repo:
            project = project or (identity.of(root) if root else "")
            repo = "" if not project or identity.is_local(project) else project
        self.repo = repo
        self.rest, self.graphql = transport or gh_transport(str(settings.tracker.get("gh", "gh")))
        self._milestones: dict[str, dict[str, Any]] | None = None

    # ---- the mapping --------------------------------------------------------------------------------------------

    def where(self) -> str:
        return f"GitHub Issues · {self.repo or 'no repo'}"

    def link(self) -> str:
        return f"https://github.com/{self.repo}/issues" if self.repo else ""

    def check(self) -> list[str]:
        problems = [] if re.fullmatch(r"[\w.-]+/[\w.-]+", self.repo) else [
            "[tracker] repo: owner/name (default: this repo's origin on GitHub)"]
        unknown = set(self.settings.tracker) - {"repo", "gh"}
        problems += [f"[tracker] {k}: not a GitHub setting (repo, gh)" for k in sorted(unknown)]
        for key, where in self.settings.map.items():
            if key not in MAP_KEYS:
                problems.append(f"[tracker.map] {key}: not a field GitHub maps ({', '.join(MAP_KEYS)})")
            elif not where.startswith(MAP_KEYS[key]) or where == "label:":
                problems.append(f"[tracker.map] {key}: one of " + ", ".join(
                    f"`{w}<name>`" if w.endswith(":") else f"`{w}`" for w in MAP_KEYS[key]))
        return problems

    def _label(self, field: str) -> str:
        return self.map[field].removeprefix("label:")

    def _owner_name(self) -> tuple[str, str]:
        if "/" not in self.repo:
            raise TrackerError("no GitHub repo: set [tracker] repo, or give this repo an origin on GitHub")
        owner, name = self.repo.split("/", 1)
        return owner, name

    # ---- reads --------------------------------------------------------------------------------------------------

    def _task(self, node: Mapping[str, Any]) -> Task:
        labels = [n["name"] for n in self._whole(node, "labels")]
        used: set[str] = set()

        def by_prefix(field: str) -> str:
            prefix = self._label(field)
            for name in labels:
                if name.startswith(prefix) and len(name) > len(prefix):
                    used.add(name)
                    return name[len(prefix):]
            return ""

        kind, priority, size = by_prefix("kind"), by_prefix("priority"), by_prefix("size")
        staged = [s for s in STAGE_LABELS if self._label(s) in labels]
        used.update(self._label(s) for s in staged)
        if node["state"] == "OPEN":
            status = staged[0] if staged else "open"
        else:
            status = "dropped" if node.get("stateReason") in ("NOT_PLANNED", "DUPLICATE") else "done"
        body = node.get("body") or ""
        marker = ""
        if found := MARKER.search(body):
            marker, body = found["old"], body[:found.start()]
        milestone = node.get("milestone") or {}
        extra: dict[str, Any] = {}
        if people := [a["login"] for a in self._whole(node, "assignees")]:
            extra["assignees"] = people
        if author := (node.get("author") or {}).get("login"):
            extra["author"] = author
        if other := [name for name in labels if name not in used]:
            extra["labels"] = other
        if milestone.get("dueOn"):
            extra["bucket due"] = milestone["dueOn"][:10]
        if node.get("stateReason") == "DUPLICATE":
            extra["closed as"] = "duplicate"
        return Task(
            key=str(node["number"]), title=node["title"], status=status, body=body.strip(), kind=kind,
            bucket=milestone.get("title", ""), priority=priority, size=size,
            parent=str((node.get("parent") or {}).get("number") or ""),
            blocked_by=tuple(str(n["number"]) for n in self._whole(node, "blockedBy")),
            url=node["url"], created=node["createdAt"], updated=node["updatedAt"], closed=node.get("closedAt") or "",
            marker=marker, extra=extra, comments=self._comments(node),
            prs=tuple({"number": p["number"], "url": p["url"], "state": p["state"].lower(), "title": p["title"]}
                      for p in self._whole(node, "closedByPullRequestsReferences")))

    def _whole(self, node: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
        """Every node of one of the issue's lists (CONNECTIONS): the page the issue came with, then the rest."""
        page = node.get(name) or {}
        found = list(page.get("nodes") or [])
        while (page.get("pageInfo") or {}).get("hasNextPage"):
            owner, repo = self._owner_name()
            issue = self.graphql(MORE[name], {"owner": owner, "name": repo, "number": node["number"],
                                              "after": page["pageInfo"]["endCursor"]})
            page = ((issue.get("repository") or {}).get("issue") or {}).get(name) or {}
            found += page.get("nodes") or []
        return found

    def _comments(self, node: Mapping[str, Any]) -> tuple[dict[str, str], ...]:
        """Every comment on the issue."""
        return tuple({"author": (c.get("author") or {}).get("login") or "ghost", "at": c.get("createdAt") or "",
                      "body": (c.get("body") or "").strip()} for c in self._whole(node, "comments"))

    def _list(self, since: str = "") -> list[Task]:
        owner, name = self._owner_name()
        out, after = [], None
        while True:
            data = self.graphql(LIST, {"owner": owner, "name": name, "after": after, "since": since or None})
            repo = data.get("repository")
            if repo is None:
                raise NotFound(f"no GitHub repo {self.repo}")
            page = repo["issues"]
            out += [self._task(n) for n in page["nodes"]]
            if not page["pageInfo"]["hasNextPage"]:
                return out
            after = page["pageInfo"]["endCursor"]

    def tasks(self) -> list[Task]:
        return self._list()

    def changes(self, since: str) -> tuple[list[Task], str]:
        found = self._list(since)
        latest = max([since, *(t.updated for t in found)]) if found else since
        return found, latest

    def get(self, key: str) -> Task:
        owner, name = self._owner_name()
        if not key.isdigit():
            raise NotFound(f"no issue {key}: a GitHub key is the issue's number")
        issue = (self.graphql(ONE, {"owner": owner, "name": name, "number": int(key)}).get("repository") or {}).get("issue")
        if issue is None:
            raise NotFound(f"no issue #{key} in {self.repo}")
        return self._task(issue)

    def buckets(self) -> list[Bucket]:
        return [Bucket(name=m["title"], due=(m.get("due_on") or "")[:10], state=m["state"],
                       description=m.get("description") or "", url=m.get("html_url", ""))
                for m in self._milestone_map(refresh=True).values()]

    def _milestone_map(self, refresh: bool = False) -> dict[str, dict[str, Any]]:
        if self._milestones is None or refresh:
            found = gh_mod.api_all(Path("."), f"repos/{self.repo}/milestones?state=all",
                                   get=lambda path: self.rest("GET", path, None))
            self._milestones = {m["title"]: m for m in found}
        return self._milestones

    # ---- writes -------------------------------------------------------------------------------------------------

    def _milestone_number(self, title: str) -> int:
        milestones = self._milestone_map()
        if title not in milestones:
            made = self.rest("POST", f"repos/{self.repo}/milestones", {"title": title})
            milestones[title] = made
        return int(milestones[title]["number"])

    def _issue_id(self, key: str) -> int:
        return int(self.rest("GET", f"repos/{self.repo}/issues/{key}", None)["id"])

    def _labels(self, current: list[str], values: Mapping[str, Any]) -> list[str]:
        labels = list(current)
        for field in ("kind", "priority", "size"):
            if field in values:
                prefix = self._label(field)
                labels = [n for n in labels if not n.startswith(prefix)]
                if values[field]:
                    labels.append(prefix + values[field])
        if "status" in values:
            stages = {self._label(s) for s in STAGE_LABELS}
            labels = [n for n in labels if n not in stages]
            if values["status"] in STAGE_LABELS:
                labels.append(self._label(values["status"]))
        return labels

    def _state(self, status: str) -> dict[str, Any]:
        if status in ("done", "dropped"):
            return {"state": "closed", "state_reason": "completed" if status == "done" else "not_planned"}
        return {"state": "open"}

    def _links(self, key: str, parent: str | None, blocked_by: tuple[str, ...] | None, was: Task | None) -> None:
        if parent is not None and parent != (was.parent if was else ""):
            if was and was.parent:
                self.rest("DELETE", f"repos/{self.repo}/issues/{was.parent}/sub_issue",
                          {"sub_issue_id": self._issue_id(key)})
            if parent:
                self.rest("POST", f"repos/{self.repo}/issues/{parent}/sub_issues", {"sub_issue_id": self._issue_id(key)})
        if blocked_by is not None:
            before = set(was.blocked_by) if was else set()
            for gone in sorted(before - set(blocked_by)):
                self.rest("DELETE", f"repos/{self.repo}/issues/{key}/dependencies/blocked_by/{self._issue_id(gone)}",
                          None)
            for new in [b for b in blocked_by if b not in before]:
                self.rest("POST", f"repos/{self.repo}/issues/{key}/dependencies/blocked_by",
                          {"issue_id": self._issue_id(new)})

    def _refuse(self, problems: list[str]) -> None:
        if problems:
            raise Refused("; ".join(problems))

    def create(self, draft: Draft) -> Task:
        self._refuse(draft_problems(draft, self.settings.kind_ids or None))
        body = draft.body + (f"\n\n<!-- factory:moved-from {draft.marker} -->" if draft.marker else "")
        values = draft.values()
        made: dict[str, Any] = {"title": draft.title, "body": body,
                                "labels": self._labels([], {k: values[k] for k in ("kind", "priority", "size", "status")})}
        if draft.bucket:
            made["milestone"] = self._milestone_number(draft.bucket)
        issue = self.rest("POST", f"repos/{self.repo}/issues", made)
        key = str(issue["number"])
        if draft.status in ("done", "dropped"):
            self.rest("PATCH", f"repos/{self.repo}/issues/{key}", self._state(draft.status))
        self._links(key, draft.parent or None, draft.blocked_by or None, None)
        return self.get(key)

    def update(self, key: str, change: Change) -> Task:
        self._refuse(change_problems(change, self.settings.kind_ids or None))
        was = self.get(key)
        values = dict(change.values)
        self._refuse([f"#{key} can't be blocked by itself" for b in values.get("blocked_by", ()) if b == key])
        patch: dict[str, Any] = {k: values[k] for k in ("title", "body") if k in values}
        if "body" in values and was.marker:
            patch["body"] = values["body"] + f"\n\n<!-- factory:moved-from {was.marker} -->"
        if {"kind", "priority", "size", "status"} & set(values):
            current = self.rest("GET", f"repos/{self.repo}/issues/{key}", None)
            patch["labels"] = self._labels([n["name"] for n in current.get("labels", [])], values)
        if "bucket" in values:
            patch["milestone"] = self._milestone_number(values["bucket"]) if values["bucket"] else None
        if "status" in values and values["status"] != was.status:
            patch.update(self._state(values["status"]))
        if patch:
            self.rest("PATCH", f"repos/{self.repo}/issues/{key}", patch)
        self._links(key, values.get("parent"), tuple(values["blocked_by"]) if "blocked_by" in values else None, was)
        return self.get(key)

    def setup(self) -> list[str]:
        """The labels the mapping needs (each kind, priority and size, in progress and approved) and the plan's milestones."""
        made = []
        have = {n["name"] for n in gh_mod.api_all(Path("."), f"repos/{self.repo}/labels",
                                                  get=lambda path: self.rest("GET", path, None))}
        wanted = [(self._label("in_progress"), "in_progress", "work has started")]
        wanted += [(self._label("approved"), "approved", "approved: to do")]
        wanted += [(self._label("kind") + k.id, "kind", f"{k.label} ({k.department})") for k in self.settings.kinds]
        wanted += [(self._label("priority") + p, "priority", f"priority {p}") for p in ("P0", "P1", "P2", "P3")]
        wanted += [(self._label("size") + s, "size", f"size {s}") for s in ("S", "M", "L", "XL")]
        for name, field, description in wanted:
            if name not in have:
                self.rest("POST", f"repos/{self.repo}/labels",
                          {"name": name, "color": LABEL_COLOURS[field], "description": description})
                made.append(f"label {name}")
        milestones = self._milestone_map(refresh=True)
        for title in [*self.settings.order, *self.settings.parked]:
            if title not in milestones:
                self._milestone_number(title)
                made.append(f"milestone {title}")
        return made

    def reference(self, key: str, closing: bool) -> str:
        return f"Closes #{key}" if closing else f"Part of #{key}"


@register(Adapter("github", "GitHub Issues", (
    Option("repo", "Repository", "owner/name; empty: this repo's origin"),), DEFAULT_MAP,
    "in_progress, approved, kind, priority, size: label:<prefix>; bucket: milestone"))
def make(settings: TaskSettings, root: Path, project: str = "") -> GitHubTracker:
    return GitHubTracker(settings, root, project=project)
