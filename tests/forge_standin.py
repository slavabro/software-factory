"""A stand-in forge for whole-flow scenarios: a `gh` that answers what the factory asks of GitHub (pull requests, labels,
comments, check runs, CI runs and their logs) over a bare git origin on disk, its state in a JSON file, so the flow's
script steps (`factory step open-pr`, `factory pr checks`, `factory pr lane`, ...) run as they do against GitHub.

CI tests the tree: a commit is red while it holds `ci-red` (a failing test), and the first run of a commit holding
`ci-flaky` fails while a re-run of it passes (one flaky test), and the first run of one holding `ci-world` is
cancelled (a runner the world took away). Any other commit is green. A command it does not know
fails, and is written to `<state>.unknown`, so a scenario never passes on an answer the forge made up."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

GH_SCRIPT = r'''#!/usr/bin/env python3
import fcntl, json, os, re, subprocess, sys, zlib

STATE = os.environ["STANDIN_FORGE"]
LOCK = open(STATE + ".lock", "w")
fcntl.flock(LOCK, fcntl.LOCK_EX)  # one call at a time, as one forge answers: runs at once never lose a write
with open(STATE) as f:
    db = json.load(f)
ORIGIN = db["origin"]
args = sys.argv[1:]


def save():
    with open(STATE + ".new", "w") as f:
        json.dump(db, f)
    os.replace(STATE + ".new", STATE)


def git(*a):
    done = subprocess.run(["git", "--git-dir", ORIGIN, *a], capture_output=True, text=True)
    return done.returncode, done.stdout.strip()


def tip(branch):
    code, out = git("rev-parse", "--verify", "-q", f"refs/heads/{branch}")
    return out if code == 0 else ""


def has(sha, path):
    return bool(sha) and git("cat-file", "-e", f"{sha}:{path}")[0] == 0


def ancestor(sha, branch):
    return bool(sha) and bool(tip(branch)) and git("merge-base", "--is-ancestor", sha, tip(branch))[0] == 0


def now():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="microseconds")


def run_of(sha):
    """The CI run of a commit, made the first time it is asked about: id, attempt, branch (the one whose push carries
    it: a pull request's, or a lane candidate's)."""
    runs = db.setdefault("runs", {})
    if sha not in runs:
        heads = git("for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads")[1].splitlines()
        branches = [b for b in db.get("branches_seen", []) if tip(b) == sha] + [
            h.split()[0] for h in heads if h.split()[1:] == [sha] and h.split()[0] != "main"]
        runs[sha] = {"id": zlib.crc32(sha.encode()) % 10**8, "attempt": 1, "branch": branches[0] if branches else "",
                     "started": now()}
        save()
    return runs[sha]


def conclusion(sha, attempt=None):
    """How the commit's run ended: its latest attempt, or the one `attempt` names."""
    attempt = attempt or run_of(sha)["attempt"]
    if has(sha, "ci-red"):
        return "failure"
    if has(sha, "ci-flaky") and attempt == 1:
        return "failure"
    if has(sha, "ci-world") and attempt == 1:
        return "cancelled"
    return "success"


def check_runs(sha):
    """The commit's checks: running for one reading after a re-run was asked for (as CI shows it), then done."""
    r = run_of(sha)
    if r.get("running"):
        r["running"] -= 1
        save()
        return [{"name": n, "status": "in_progress", "conclusion": None, "html_url": "https://ci.example/" + sha[:7],
                 "started_at": r["started"]} for n in ("Tests", "CI OK")]
    c = conclusion(sha)
    return [{"name": n, "status": "completed", "conclusion": c, "html_url": "https://ci.example/" + sha[:7],
             "started_at": r["started"]} for n in ("Tests", "CI OK")]


def pr_json(n):
    p = db["prs"][str(n)]
    head = tip(p["branch"]) or p["head"]
    state = p.get("state", "OPEN")
    if state == "OPEN" and ancestor(head, p["base"]):
        state = "MERGED"
    clean = git("merge-tree", "--write-tree", tip(p["base"]), head)[0] == 0 if head else True
    return {"number": int(n), "title": p["title"], "url": f"https://forge.example/pull/{n}", "state": state,
            "isDraft": False, "isCrossRepository": False, "mergeable": "MERGEABLE" if clean else "CONFLICTING",
            "headRefName": p["branch"], "headRefOid": head, "baseRefName": p["base"], "body": p.get("body", ""),
            "author": {"login": "factory"}, "labels": [{"name": l} for l in sorted(p.get("labels", []))],
            "mergeCommit": {"oid": tip(p["base"])} if state == "MERGED" else None,
            "mergedAt": "2026-12-23T00:00:00Z" if state == "MERGED" else None,
            "updatedAt": "2026-12-23T00:00:00Z", "comments": [{"body": b} for b in p.get("comments", [])],
            "files": [{"path": x} for x in files_of(n)],
            "statusCheckRollup": [{"name": c["name"], "status": c["status"].upper(),
                                   "conclusion": (c["conclusion"] or "").upper(), "startedAt": c["started_at"]}
                                  for c in check_runs(head)] if head else []}


def files_of(n):
    p = db["prs"][str(n)]
    head = tip(p["branch"]) or p["head"]
    code, base = git("merge-base", tip(p["base"]), head)
    return git("diff", "--name-only", base, head)[1].split() if code == 0 else []


def opt(name, default=None):
    return args[args.index(name) + 1] if name in args else default


def current_pr():
    branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
    return next((n for n, p in db["prs"].items() if p["branch"] == branch and p.get("state", "OPEN") == "OPEN"), None)


def out(value, query=None):
    if query == ".number":
        print(value["number"])
    elif query:
        unknown()
    else:
        print(json.dumps(value))


def unknown():
    with open(STATE + ".unknown", "a") as f:
        f.write(json.dumps(args) + "\n")
    print("the stand-in forge does not know: gh " + " ".join(args), file=sys.stderr)
    sys.exit(1)


db.setdefault("prs", {})
cmd = args[:2]
if cmd == ["pr", "view"]:
    n = args[2] if len(args) > 2 and not args[2].startswith("-") else current_pr()
    if n is None or str(n) not in db["prs"]:
        print("no pull requests found for branch", file=sys.stderr)
        sys.exit(1)
    out(pr_json(n), opt("-q") or opt("--jq"))
elif cmd == ["pr", "list"]:
    head, label, state = opt("--head"), opt("--label"), opt("--state", "open").upper()
    got = [pr_json(n) for n in db["prs"]]
    got = [p for p in got if (state == "ALL" or p["state"] == state) and (not head or p["headRefName"] == head)
           and (not label or label in [x["name"] for x in p["labels"]])]
    if opt("--jq") == "length > 0":
        print("true" if got else "false")
    else:
        print(json.dumps(got))
elif cmd == ["pr", "create"]:
    n = str(len(db["prs"]) + 1)
    branch = opt("--head")
    db.setdefault("branches_seen", []).append(branch)
    db["prs"][n] = {"branch": branch, "base": opt("--base"), "title": opt("--title"), "head": tip(branch),
                    "body": open(opt("--body-file")).read(), "labels": [opt("--label")] if "--label" in args else []}
    save()
    print(f"https://forge.example/pull/{n}")
elif cmd == ["pr", "edit"]:
    p = db["prs"][args[2]]
    if "--body-file" in args:
        p["body"] = open(opt("--body-file")).read()
    if "--body" in args:
        p["body"] = opt("--body")
    if "--title" in args:
        p["title"] = opt("--title")
    labels = set(p.get("labels", []))
    if "--add-label" in args:
        labels.add(opt("--add-label"))
    if "--remove-label" in args:
        labels.discard(opt("--remove-label"))
    p["labels"] = sorted(labels)
    save()
elif cmd == ["pr", "comment"]:
    db["prs"][args[2]].setdefault("comments", []).append(opt("--body"))
    save()
elif cmd == ["label", "create"]:
    labels = db.setdefault("labels", [])
    if args[2] in labels:
        print("label already exists", file=sys.stderr)
        sys.exit(1)
    labels.append(args[2])
    save()
elif cmd == ["run", "list"] and "--commit" in args:
    sha = opt("--commit")
    r = run_of(sha)
    running = bool(r.get("running"))  # a re-run asked for goes until the checks were read once more
    print(json.dumps([{"databaseId": r["id"], "status": "in_progress" if running else "completed",
                       "conclusion": "" if running else conclusion(sha), "attempt": r["attempt"]}]))
elif cmd == ["run", "list"]:  # the event reader's list: a re-run shows running once, then finished, as CI goes on
    listed = []
    for sha, r in db.get("runs", {}).items():
        if opt("--branch") not in (None, r["branch"]):
            continue
        running = bool(r.get("running"))
        if running:
            r["running"] -= 1
        listed.append({"databaseId": r["id"], "status": "in_progress" if running else "completed",
                       "conclusion": "" if running else conclusion(sha), "workflowName": "CI", "headSha": sha,
                       "headBranch": r["branch"], "url": f"https://ci.example/runs/{r['id']}",
                       "attempt": r["attempt"], "updatedAt": ""})
    save()
    print(json.dumps(listed))
elif cmd == ["run", "rerun"]:
    sha = next(s for s, r in db.get("runs", {}).items() if str(r["id"]) == args[2])
    db["runs"][sha]["attempt"] += 1
    db["runs"][sha]["running"] = 1
    db["runs"][sha]["started"] = now()  # a re-run's jobs start after the ones before
    db.setdefault("reruns", []).append(sha)
    save()
elif cmd == ["run", "view"] and "--log-failed" in args:
    sha = next(s for s, r in db.get("runs", {}).items() if str(r["id"]) == args[2])
    why = "ci-red is in the tree" if has(sha, "ci-red") else "a flaky test"
    print(f"Tests\tRun tests\tFAILED tests/test_work.py::test_it - {why}")
elif cmd == ["run", "view"] and "--attempt" in args:  # how one earlier attempt of a run ended
    sha = next(s for s, r in db.get("runs", {}).items() if str(r["id"]) == args[2])
    print(json.dumps({"conclusion": conclusion(sha, int(opt("--attempt")))}))
elif args[:1] == ["api"]:
    method = opt("-X", "GET")
    path = next(a for a in args[1:] if a.startswith("repos/"))
    rest = re.sub(r"^repos/\{owner\}/\{repo\}/", "", path)
    route, _, query = rest.partition("?")
    params = dict(kv.split("=", 1) for kv in query.split("&") if "=" in kv)
    m = re.fullmatch(r"pulls/(\d+)/files", route)
    if m:
        print(json.dumps([[{"filename": x} for x in files_of(m[1])]]))
    elif (m := re.fullmatch(r"commits/([0-9a-f]+)/check-runs", route)):
        runs = check_runs(m[1])
        if "check_name" in params:
            runs = [r for r in runs if r["name"] == params["check_name"].replace("%20", " ")]
        print(json.dumps({"check_runs": runs}))
    elif route == "commits":
        sha = tip(params.get("sha", "main"))
        print(json.dumps([{"sha": sha}] if sha else []))
    elif (m := re.fullmatch(r"compare/([^.]+)\.\.\.(.+)", route)):
        ahead = git("rev-list", "--count", f"{m[1]}..{m[2]}")[1] or "0"
        names = git("diff", "--name-only", f"{m[1]}...{m[2]}")[1].split()
        print(json.dumps({"ahead_by": int(ahead), "files": [{"filename": x} for x in names]}))
    elif (m := re.fullmatch(r"git/refs?/heads/(.+)", route)):
        sha = tip(m[1].replace("%2F", "/"))
        if method == "DELETE":
            git("update-ref", "-d", f"refs/heads/{m[1]}")
        elif not sha:
            print("gh: Not Found (HTTP 404)", file=sys.stderr)
            sys.exit(1)
        else:
            print(json.dumps({"object": {"sha": sha}}))
    elif route == "pulls":  # the REST list, newest change first, one page (the stand-in holds fewer than one)
        listed = [pr_json(n) for n in db["prs"]] if params.get("page", "1") == "1" else []
        print(json.dumps([{"number": p["number"], "state": "open" if p["state"] == "OPEN" else "closed",
                           "merged_at": p["mergedAt"], "head": {"ref": p["headRefName"], "sha": p["headRefOid"]},
                           "title": p["title"], "html_url": p["url"], "updated_at": p["updatedAt"],
                           "created_at": p["updatedAt"]} for p in listed
                          if params.get("state", "open") == "all" or p["state"] == "OPEN"]))
    elif route == "actions/runs":
        print(json.dumps({"workflow_runs": [
            {"id": r["id"], "name": "CI", "status": "completed", "conclusion": conclusion(s), "head_sha": s,
             "head_branch": r["branch"], "event": "push", "run_attempt": r["attempt"],
             "html_url": f"https://ci.example/runs/{r['id']}"} for s, r in db.get("runs", {}).items()]}))
    else:
        unknown()
else:
    unknown()
'''


class StandinForge:
    """The forge's state, as a test reads and sets it, and the folder whose `gh` answers from it."""

    def __init__(self, base: Path, origin: Path) -> None:
        self.state = base / "forge.json"
        self.bin = base / "forge-bin"
        self.bin.mkdir(parents=True, exist_ok=True)
        gh = self.bin / "gh"
        gh.write_text(GH_SCRIPT)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.state.write_text(json.dumps({"origin": str(origin), "prs": {}}))

    def env(self) -> dict[str, str]:
        """What a process needs to use this forge: its state, and its `gh` first on PATH."""
        return {"STANDIN_FORGE": str(self.state), "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}

    def read(self) -> dict:
        return json.loads(self.state.read_text())  # written whole, by a rename: never read half-written

    def pr(self, number: int) -> dict:
        return self.read()["prs"][str(number)]

    def unknown(self) -> list[list[str]]:
        """The commands asked that the forge does not know (each one failed)."""
        path = Path(str(self.state) + ".unknown")
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def reruns(self) -> int:
        return len(self.read().get("reruns", []))
