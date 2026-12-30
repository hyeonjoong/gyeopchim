"""Count real calls in Claude Code transcripts. Only names, days and who asked are kept, never the text."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from .compare import clashes
from .inventory import Item


@dataclass
class Listing:
    at: str
    shown: dict[str, str]  # name -> description as the model saw it


@dataclass
class History:
    calls: list[tuple[str, str, date, str]] = field(default_factory=list)  # kind, name, day, typed/named/self
    first: date | None = None
    last: date | None = None
    files: int = 0
    unreadable: int = 0
    listing: Listing | None = None


def _day(stamp: object) -> date | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone().date()
    except (ValueError, OverflowError, OSError):
        return None


def _without(text: str, start: str, end: str) -> str:
    out, at = [], 0
    while (i := text.find(start, at)) >= 0:
        out.append(text[at:i])
        j = text.find(end, i)
        if j < 0:
            return "".join(out)
        at = j + len(end)
    return "".join(out) + text[at:]


def _content(d: dict) -> object:
    m = d.get("message")
    return m.get("content") if isinstance(m, dict) else None


def _typed_text(d: dict) -> str | None:
    if d.get("isMeta") or d.get("isCompactSummary") or d.get("isSidechain") or d.get("toolUseResult") is not None:
        return None
    c = _content(d)
    if isinstance(c, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
            return None
        c = "\n".join(str(x.get("text", "")) for x in c if isinstance(x, dict) and x.get("type") == "text")
    if not isinstance(c, str):
        return None
    c = _without(c, "<system-reminder>", "</system-reminder>")
    return None if c.lstrip().startswith(("<local-command", "<task-notification", "Caveat:")) else c


def says(name: str, text: str) -> bool:
    """Does the text contain the name of a skill as a word of its own? Hyphens may be written as spaces."""
    text = text.lower()
    bare = name.split(":")[-1].lower()
    for want in {bare, bare.replace("-", " ").replace("_", " ")}:
        at = text.find(want)
        while want and at >= 0:
            before, after = text[at - 1 : at], text[at + len(want) : at + len(want) + 1]
            if not any(c.isascii() and (c.isalnum() or c in "_-") for c in before + after):
                return True
            at = text.find(want, at + 1)
    return False


def parse_listing(d: dict, attachment: dict) -> Listing | None:
    content, names = attachment.get("content"), attachment.get("names")
    if not isinstance(content, str) or not isinstance(names, list):
        return None
    known = sorted((str(n) for n in names), key=len, reverse=True)
    shown: dict[str, str] = {}
    current = ""
    for line in content.split("\n"):
        hit = next((n for n in known if line == f"- {n}" or line.startswith(f"- {n}:")), None) if line.startswith("- ") else None
        if hit is not None:
            current = hit
            shown[hit] = line[len(hit) + 3 :].strip()
        elif current:
            shown[current] += "\n" + line
    return Listing(str(d.get("timestamp", "")), shown)


def scan(files: Iterable[Path]) -> History:
    h = History()
    seen: set[str] = set()
    newest: tuple[str, dict, dict] | None = None
    for f in files:
        said = ""
        try:
            lines = f.open("rb")
        except OSError:
            h.unreadable += 1
            continue
        h.files += 1
        with lines:
            for raw in lines:
                tool = b'"assistant"' in raw and (b'"Skill"' in raw or b'"Agent"' in raw or b'"Task"' in raw or b'"mcp__' in raw)
                listing = b'"skill_listing"' in raw and b'"attachment"' in raw
                person = b'"user"' in raw and b'"tool_result"' not in raw
                if not (tool or listing or person):
                    continue
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                kind, day = d.get("type"), _day(d.get("timestamp"))
                if day:
                    h.first = min(h.first or day, day)
                    h.last = max(h.last or day, day)
                if kind == "attachment" and isinstance(d.get("attachment"), dict) and d["attachment"].get("type") == "skill_listing":
                    a = d["attachment"]
                    at = str(d.get("timestamp", ""))
                    usable = isinstance(a.get("content"), str) and isinstance(a.get("names"), list)
                    if usable and a.get("isInitial") and not d.get("isSidechain") and (newest is None or at > newest[0]):
                        newest = (at, d, a)
                elif kind == "user":
                    text = _typed_text(d)
                    if text is None:
                        continue
                    said = text
                    i = text.find("<command-name>")
                    j = text.find("</command-name>", i)
                    uid = str(d.get("uuid") or "")
                    if 0 <= i < j and day and not (uid and uid in seen):
                        seen.add(uid)
                        h.calls.append(("skill", text[i + 14 : j].strip().lstrip("/"), day, "typed"))
                elif kind == "assistant" and day:
                    content = _content(d)
                    for b in content if isinstance(content, list) else []:
                        if not isinstance(b, dict) or b.get("type") != "tool_use" or str(b.get("id")) in seen:
                            continue
                        name, given = str(b.get("name", "")), b.get("input") if isinstance(b.get("input"), dict) else {}
                        if name == "Skill":
                            what, called = "skill", str(given.get("skill") or given.get("command") or "").lstrip("/")
                        elif name in ("Agent", "Task"):
                            what, called = "agent", str(given.get("subagent_type") or "")
                        elif name.startswith("mcp__"):
                            what, called = "mcp", name[5:].split("__")[0]
                        else:
                            continue
                        if b.get("id"):
                            seen.add(str(b["id"]))
                        if called:
                            asked = not d.get("isSidechain") and says(called, said)
                            h.calls.append((what, called, day, "named" if asked else "self"))
    if newest:
        h.listing = parse_listing(newest[1], newest[2])
    return h


def transcripts(home: Path) -> list[Path]:
    """Session files, oldest first, so that a resumed session is counted where it first happened."""
    out = []
    root = home / "projects"
    for p in root.rglob("*.jsonl") if root.is_dir() else []:
        try:
            out.append((p.stat().st_mtime, str(p), p))
        except OSError:
            continue
    return [p for _, _, p in sorted(out)]


@dataclass
class Use:
    days: list[date] = field(default_factory=list)
    typed: int = 0
    named: int = 0
    self: int = 0

    @property
    def last(self) -> date | None:
        return max(self.days, default=None)


def _server(name: str) -> str:
    """An MCP server as it stands in a tool name: every other character is an underscore there."""
    return re.sub(r"[^a-z0-9_-]", "_", name.lower())


def assign(items: list[Item], h: History, since: date) -> tuple[dict[int, Use], dict[str, int]]:
    """Give every call to the installed item it reached. Days are kept for all time, the three counts from `since` on."""
    index: dict[tuple[str, str], Item] = {}
    for i in items:
        g = "skill" if i.kind == "command" else i.kind
        index.setdefault((g, i.call.lower()), i)
        if i.source == "synced":
            index.setdefault((g, f"anthropic-skills:{i.name}".lower()), i)
    for c in clashes(items):
        g = "skill" if c.items[0].kind == "command" else c.items[0].kind
        if c.wins:
            index[(g, c.name.lower())] = c.wins
    for i in items:
        index.setdefault(("skill" if i.kind == "command" else i.kind, i.name.lower()), i)
    for i in items:  # the folder name of a skill calls it too
        if i.kind == "skill" and not i.source.startswith("plugin:"):
            index.setdefault(("skill", i.path.parent.name.lower()), i)
    for i in items:
        if i.kind == "mcp":
            index.setdefault(("mcp", _server(i.call)), index[("mcp", i.call.lower())])
    use = {id(i): Use() for i in items}
    unknown: dict[str, int] = {}
    for kind, name, day, by in h.calls:
        i = index.get((kind, name.lower()))
        if i is None:
            if by != "typed" and day >= since:
                unknown[f"{kind} {name}"] = unknown.get(f"{kind} {name}", 0) + 1
            continue
        u = use[id(i)]
        u.days.append(day)
        if day >= since:
            setattr(u, by, getattr(u, by) + 1)
    return use, unknown
