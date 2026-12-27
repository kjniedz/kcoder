"""Businesses: the folders one business lives in, its notes, and the routines
that report on it.

A business groups project folders and has one notes folder (about.md, anything
else the owner drops in, and reports/). A routine is a schedule (schedules.py)
tied to a business: when it is due kcoder gathers the facts itself (commits,
uncommitted work, open pull requests), hands them to a read-only session in the
notes folder, and files that session's final reply as a report. Reports wait
in the inbox until they are read. Routines only read: an agent drafts, the
owner decides.

<data dir>/businesses.json: {"businesses": [...]}
business: {"id", "name", "about", "folders": [path], "notes": path, "created"}
<data dir>/reports.json: {"reports": [...]}     newest last, the last MAX_REPORTS kept
report: {"id", "business", "schedule", "name", "text", "ts", "sid", "read", "file"}
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import time
import uuid

from . import paths

BUSINESS_PATH = os.path.join(paths.DATA_DIR, "businesses.json")
REPORTS_PATH = os.path.join(paths.DATA_DIR, "reports.json")
MAX_REPORTS = 300
MAX_REPORT_CHARS = 60_000

# the three routines a new business starts with. `ask` is what the report must answer; the owner can edit it.
PRESETS = [
    {"preset": "morning", "name": "Morning brief", "every": "day", "at": "08:00", "weekday": 0, "days": 1,
     "ask": "What changed since yesterday, in one short list. What is stuck or waiting on the owner. "
            "Then the three things most worth doing today, in order, each with one line of why."},
    {"preset": "weekly", "name": "Weekly review", "every": "week", "at": "09:00", "weekday": 0, "days": 7,
     "ask": "What shipped this week, by project. What was planned (see the notes) and did not move. "
            "Which decisions the owner has to make this week, each as a question with the options and the one you would pick. "
            "End with one thing to stop doing."},
    {"preset": "loose", "name": "Loose ends", "every": "week", "at": "15:00", "weekday": 4, "days": 14,
     "ask": "Everything left half done: uncommitted work, open pull requests, branches nobody touched, "
            "promises in the notes with no commit behind them. For each one say finish, hand off or drop, and why."},
]

ABOUT_TEMPLATE = """# {name}

{about}

Write here what an assistant would need to know to be useful: what the business
sells and to whom, this quarter's goals, prices, the numbers you watch, who does
what. Plain notes are fine. Every routine reads this file first.

Reports are saved in the reports folder beside this file.
"""


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s[:40] or "business"


def _git(path: str, *args: str, timeout: float = 6) -> str:
    try:
        out = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return out.stdout if out.returncode == 0 else ""


def folder_facts(path: str, days: float = 1, prs: bool = False) -> dict:
    """What happened in one project folder: commits in the last `days`, uncommitted files, open pull requests."""
    path = os.path.abspath(os.path.expanduser(path))
    f = {"path": path, "name": os.path.basename(path.rstrip("/")) or path, "exists": os.path.isdir(path), "git": False,
         "commits": [], "commit_count": 0, "uncommitted": 0, "branch": "", "last_commit": None, "prs": []}
    if not f["exists"]:
        return f
    top = _git(path, "rev-parse", "--show-toplevel").strip()
    if not top:
        return f
    f["git"] = True
    f["branch"] = _git(path, "rev-parse", "--abbrev-ref", "HEAD").strip()
    log = _git(path, "log", f"--since={int(days * 24)} hours ago", "--branches", "--remotes", "--no-merges", "--date=short", "--pretty=%h\t%ad\t%an\t%s", "-n", "200")
    rows = [line.split("\t", 3) for line in log.splitlines() if line.count("\t") >= 3]
    f["commit_count"] = len(rows)
    f["commits"] = [{"hash": r[0], "date": r[1], "author": r[2], "subject": r[3][:160]} for r in rows[:40]]
    last = _git(path, "log", "-1", "--branches", "--remotes", "--pretty=%ct").strip()
    f["last_commit"] = float(last) if last.isdigit() else None
    f["uncommitted"] = len([x for x in _git(path, "status", "--porcelain").splitlines() if x.strip()])
    if prs:
        try:
            out = subprocess.run(["gh", "pr", "list", "--state", "open", "--limit", "20", "--json", "number,title,isDraft,updatedAt"],
                                 cwd=path, capture_output=True, text=True, timeout=10)
            if out.returncode == 0:
                f["prs"] = [{"number": p.get("number"), "title": str(p.get("title") or "")[:140], "draft": bool(p.get("isDraft")),
                             "updated": str(p.get("updatedAt") or "")[:10]} for p in json.loads(out.stdout or "[]")]
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
    return f


def facts_text(facts: list) -> str:
    out = []
    for f in facts:
        out.append(f"## {f['name']}  ({f['path']})")
        if not f["exists"]:
            out.append("This folder is missing.")
        elif not f["git"]:
            out.append("Not a git repository: no history to read. Read its files instead.")
        else:
            last = dt.datetime.fromtimestamp(f["last_commit"]).strftime("%Y-%m-%d") if f["last_commit"] else "never"
            out.append(f"Branch {f['branch'] or '?'}. Last commit {last}. {f['uncommitted']} uncommitted file(s). {f['commit_count']} commit(s) in the period.")
            for c in f["commits"]:
                out.append(f"- {c['date']} {c['hash']} {c['subject']} ({c['author']})")
            if f["commit_count"] > len(f["commits"]):
                out.append(f"- and {f['commit_count'] - len(f['commits'])} more")
            for p in f["prs"]:
                out.append(f"- open pull request #{p['number']}{' (draft)' if p['draft'] else ''}: {p['title']}, last updated {p['updated']}")
        out.append("")
    return "\n".join(out).strip() or "No project folders are attached to this business."


def routine_prompt(biz: dict, sched: dict, facts: list, extra: str = "") -> str:
    """The whole first message of a routine's session."""
    preset = next((p for p in PRESETS if p["preset"] == sched.get("preset")), None)
    days = (preset or {}).get("days") or (7 if sched.get("every") == "week" else 1)
    folders = "\n".join(f"- {p}" for p in biz.get("folders") or []) or "- none"
    return (
        f"Write the \"{sched.get('name') or 'report'}\" report for {biz['name']}, a business its owner runs with kcoder."
        + (f" {biz['about'].strip()}" if (biz.get("about") or "").strip() else "") + "\n\n"
        "# Rules\n\n"
        "This is a report, not a work session. Only read: change no file, run nothing that changes state, send or publish nothing, spend nothing. "
        "Your final reply is the report: the owner reads it in their kcoder inbox, often on a phone, so do not write it to a file. "
        "Markdown, under 400 words, plain words, no preamble. Start with what the owner must decide or do, then the evidence. "
        "Use only what is below and what you read in the folders. Where you do not know, say so; never guess a number, a date or a name.\n\n"
        "# Where to look\n\n"
        f"The business's notes are in this folder ({biz['notes']}): read about.md first, then anything else that helps. Earlier reports are in reports/, newest by file name.\n"
        f"Project folders you may read:\n{folders}\n\n"
        f"# What kcoder gathered, {time.strftime('%A %Y-%m-%d %H:%M')}, the last {days} day(s)\n\n"
        f"{facts_text(facts)}\n"
        + (f"\n{extra.strip()}\n" if extra.strip() else "")
        + f"\n# What to write\n\n{(sched.get('text') or (preset or {}).get('ask') or '').strip()}\n"
    )


def routine_days(sched: dict) -> float:
    preset = next((p for p in PRESETS if p["preset"] == sched.get("preset")), None)
    return float((preset or {}).get("days") or (7 if sched.get("every") == "week" else 1))


def first_line(text: str, n: int = 160) -> str:
    for line in (text or "").splitlines():
        line = line.strip().lstrip("#*-> ").strip().replace("**", "")
        if line and not line.startswith("```"):
            return line if len(line) <= n else line[: n - 1] + "…"
    return ""


class Businesses:
    def __init__(self, path: str = BUSINESS_PATH, reports_path: str = REPORTS_PATH):
        self.path, self.reports_path = path, reports_path
        self.items: list = []
        self.reports: list = []
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.items = [b for b in (json.load(f).get("businesses") or []) if isinstance(b, dict) and b.get("id")]
        except (OSError, ValueError, AttributeError):
            self.items = []
        try:
            with open(self.reports_path, "r", encoding="utf-8") as f:
                self.reports = [r for r in (json.load(f).get("reports") or []) if isinstance(r, dict) and r.get("id")]
        except (OSError, ValueError, AttributeError):
            self.reports = []

    @staticmethod
    def _write(path: str, data: dict) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)

    def save(self) -> None:
        self._write(self.path, {"businesses": self.items})

    def save_reports(self) -> None:
        self.reports = self.reports[-MAX_REPORTS:]
        self._write(self.reports_path, {"reports": self.reports})

    # -- businesses ------------------------------------------------------

    def get(self, bid: str) -> dict | None:
        return next((b for b in self.items if b["id"] == bid), None)

    @staticmethod
    def clean_folders(folders) -> list:
        out = []
        for p in folders or []:
            p = os.path.abspath(os.path.expanduser(str(p).strip())) if str(p).strip() else ""
            if p and p not in out:
                if not os.path.isdir(p):
                    raise ValueError(f"no such folder: {p}")
                out.append(p)
        return out

    def add(self, name: str, about: str = "", folders=None, notes: str | None = None, projects_dir: str = "~/kcoder-projects") -> dict:
        name = (name or "").strip()[:80]
        if not name:
            raise ValueError("a business needs a name")
        if any(b["name"].lower() == name.lower() for b in self.items):
            raise ValueError(f"there is already a business called {name}")
        folders = self.clean_folders(folders)
        notes = os.path.abspath(os.path.expanduser(notes.strip())) if (notes or "").strip() else \
            os.path.join(os.path.abspath(os.path.expanduser(projects_dir)), f"{slug(name)}-notes")
        b = {"id": uuid.uuid4().hex[:8], "name": name, "about": (about or "").strip()[:600], "folders": folders, "notes": notes, "created": time.time()}
        self.ensure_notes(b)
        self.items.append(b)
        self.save()
        return b

    @staticmethod
    def ensure_notes(b: dict) -> None:
        """The notes folder, its reports folder and a starter about.md. Never writes over a file that is there."""
        os.makedirs(os.path.join(b["notes"], "reports"), exist_ok=True)
        about = os.path.join(b["notes"], "about.md")
        if not os.path.exists(about):
            with open(about, "w", encoding="utf-8") as f:
                f.write(ABOUT_TEMPLATE.format(name=b["name"], about=b.get("about") or "One line on what this business does."))

    def update(self, bid: str, **fields) -> dict:
        b = self.get(bid)
        if not b:
            raise ValueError("no such business")
        if "name" in fields and str(fields["name"]).strip():
            b["name"] = str(fields["name"]).strip()[:80]
        if "about" in fields:
            b["about"] = str(fields["about"] or "").strip()[:600]
        if "folders" in fields:
            b["folders"] = self.clean_folders(fields["folders"])
        self.save()
        return b

    def remove(self, bid: str) -> bool:
        n = len(self.items)
        self.items = [b for b in self.items if b["id"] != bid]
        self.save()
        return len(self.items) != n

    # -- reports ---------------------------------------------------------

    def add_report(self, biz: dict, sched: dict, text: str, sid: str | None = None) -> dict:
        text = (text or "").strip()[:MAX_REPORT_CHARS]
        now = time.time()
        r = {"id": uuid.uuid4().hex[:8], "business": biz["id"], "schedule": sched.get("id"), "name": sched.get("name") or "report",
             "text": text, "ts": now, "sid": sid, "read": False, "file": None}
        try:
            self.ensure_notes(biz)
            base = f"{time.strftime('%Y-%m-%d', time.localtime(now))}-{slug(r['name'])}"
            path = os.path.join(biz["notes"], "reports", base + ".md")
            i = 2
            while os.path.exists(path):
                path = os.path.join(biz["notes"], "reports", f"{base}-{i}.md")
                i += 1
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"# {r['name']}, {time.strftime('%A %Y-%m-%d', time.localtime(now))}\n\n{text}\n")
            r["file"] = path
        except OSError:
            pass
        self.reports.append(r)
        self.save_reports()
        return r

    def report(self, rid: str) -> dict | None:
        return next((r for r in self.reports if r["id"] == rid), None)

    def mark(self, rid: str, read: bool = True) -> dict | None:
        r = self.report(rid)
        if r and bool(r.get("read")) != read:
            r["read"] = read
            self.save_reports()
        return r

    def remove_report(self, rid: str) -> bool:
        """Takes the report out of the list. The copy in the notes folder stays."""
        n = len(self.reports)
        self.reports = [r for r in self.reports if r["id"] != rid]
        self.save_reports()
        return len(self.reports) != n

    def summaries(self) -> list:
        """Newest first, without the text."""
        return [{**{k: r.get(k) for k in ("id", "business", "schedule", "name", "ts", "sid", "read", "file")},
                 "first": first_line(r.get("text") or ""), "words": len((r.get("text") or "").split())}
                for r in reversed(self.reports)]
