"""Turn what was found into facts, proposals and text. Nothing here writes to the collection."""

from __future__ import annotations

import math
from datetime import date, timedelta

from .compare import WHEN, claims, clashes, copies, group
from .inventory import Item, Stock
from .usage import History, Listing, Use, assign

CAP, SHARE, CONTEXT, GAP = 1536, 0.01, 200_000, 45
RULES = "https://code.claude.com/docs/en/skills.md, read 2026-12-30"


def tokens(text: str) -> int:
    """A rough estimate: four plain characters or one Korean, Chinese or Japanese character to a token."""
    wide = sum(1 for c in text if ord(c) > 0x2E7F)
    return math.ceil((len(text) - wide) / 4 + wide)


def _cap(settings: dict) -> int:
    v = settings.get("skillListingMaxDescChars")
    return v if isinstance(v, int) and v > 0 else CAP


def entry(i: Item, cap: int) -> str:
    return f"- {i.call}" if i.name_only or not i.text else f"- {i.call}: {i.text[:cap]}"


def _shown(i: Item, listing: Listing | None) -> tuple[int, int] | None:
    """How many characters of a description the model really got, from a recorded listing: (got, of)."""
    if listing is None or not i.text:
        return None
    for name in (i.call, f"anthropic-skills:{i.name}" if i.source == "synced" else i.call):
        if name in listing.shown:
            got = listing.shown[name].rstrip()
            if got.split() == i.text.split():
                return len(i.text), len(i.text)
            if got.endswith(("\u2026", "...")) or not got:
                return len(got.rstrip("\u2026.").rstrip()), len(i.text)
            return len(i.text), len(i.text)
    return None


def _seasonal(days: list[date]) -> int:
    d = sorted(set(days))
    return max(((b - a).days for a, b in zip(d, d[1:], strict=False)), default=0)


def _groups(pairs: list[tuple[Item, Item]]) -> list[list[Item]]:
    sets: list[list[Item]] = []
    for a, b in pairs:
        hit = [s for s in sets if a in s or b in s]
        new = [x for s in hit for x in s]
        new += [x for x in (a, b) if x not in new]
        sets = [s for s in sets if s not in hit] + [new]
    return sets


def _editable(i: Item) -> bool:
    return i.source != "synced" and not i.source.startswith("plugin:")


def _off(i: Item, beaten: bool) -> str:
    """beaten: another item has the same name, so a setting by name would reach both."""
    if i.kind == "mcp":
        return "remove it from the file that lists it" if beaten else "switch it off in /mcp or remove it from the file that lists it"
    if i.source.startswith("plugin:"):
        return "switch the plugin off in /plugin"
    if i.source == "synced":
        return "turn it off for your claude.ai account"
    if i.kind == "agent":
        return "move its file out of the agents folder"
    if i.kind == "command":
        return "move its file out of the commands folder" if beaten else "add disable-model-invocation: true, which keeps /" + i.call
    if beaten:
        return "move its folder out of the skills folder"
    return 'set it to "off" or "name-only" in skillOverrides'


def build(stock: Stock, history: History | None, listing: Listing | None, days: int, today: date, context: int = CONTEXT) -> dict:
    items = stock.items
    cap = _cap(stock.settings)
    same = copies(items)
    known = {frozenset((id(c.a), id(c.b))) for c in same}
    over = claims(items, known)
    clash = clashes(items)
    listed = [i for i in items if group(i) == "skill" and not i.hidden]
    size = {id(i): tokens(entry(i, cap)) for i in listed}
    share = stock.settings.get("skillListingBudgetFraction")
    share = share if isinstance(share, (int, float)) and 0 < share <= 1 else SHARE

    since = today - timedelta(days=days)
    use: dict[int, Use] = {id(i): Use() for i in items}
    unknown: dict[str, int] = {}
    covered = False
    if history:
        use, unknown = assign(items, history, since)
        covered = history.first is not None and history.first <= since
    recent = {k: u.typed + u.named + u.self for k, u in use.items()}

    reasons: dict[int, list[str]] = {id(i): [] for i in items}
    action = {id(i): "keep" for i in items}
    names = {id(i): i.label for i in items}
    rank = lambda i: (-recent[id(i)], i.hidden != "", ["local", "user", "project", "synced", "plugin"].index(i.source.split(":")[0]), i.label)  # noqa: E731

    for s in _groups([(c.a, c.b) for c in same]):
        best, *rest = sorted(s, key=rank)
        if best.kind == "mcp":  # nothing to merge: the MCP page says the same endpoint is connected once
            for r in rest:
                reasons[id(r)].append(f"the same server as {names[id(best)]}, and Claude Code connects to it once")
            continue
        times = "once" if recent[id(best)] == 1 else f"{recent[id(best)]} times"
        why = f"called {times} in {days} days" if recent[id(best)] else "first by place, neither was called" if history else "first by place, calls not counted"
        reasons[id(best)].append(f"has {len(rest)} {'copy' if len(rest) == 1 else 'copies'}, keep this one ({why})")
        for r in rest:
            action[id(r)] = "merge"
            pairs = [(c, c.b if c.a is r else c.a) for c in same if r in (c.a, c.b)]
            c, other = min(pairs, key=lambda x: (x[1] is not best, not x[0].same, -x[0].likeness))  # in a chain of likenesses, the best one may not be near
            others = sum(1 for i in items if i.source == r.source) - 1 if r.source.startswith("plugin:") else 0
            reasons[id(r)].append(
                f"{'the same as' if c.same else 'nearly the same as'} {names[id(other)]}"
                + ("" if c.same else ", look at the difference first")
                + (f"; its plugin goes on or off as a whole, with {others} more in it" if others else "")
            )

    plugin_calls: dict[str, int] = {}
    for i in items:
        plugin_calls[i.source] = plugin_calls.get(i.source, 0) + recent[id(i)]
    beaten = {id(i): c.wins for c in clash if c.wins for i in c.items if i is not c.wins and not i.source.startswith("plugin:")}
    seasonal, quiet = [], []
    for i in items:
        k = id(i)
        gap = _seasonal(use[k].days)
        if history and not recent[k] and gap >= GAP:
            seasonal.append({"item": i.label, "last": str(use[k].last), "longest_gap_days": gap})
            reasons[k].append(f"not called in {days} days, but it came back after a gap of {gap} days before")
        age = max((today - date.fromtimestamp(i.changed)).days, 0) if i.changed else days
        missing = "points to missing " + ", ".join(i.broken[:3]) + (f" and {len(i.broken) - 3} more" if len(i.broken) > 3 else "") if i.broken else ""
        if history and history.first and not recent[k]:
            # A fact, not a proposal: quiet alone is no reason to switch anything off.
            remark = f"its file is only {age} days old" if age < days else f"came back after {gap} days before" if gap >= GAP else ""
            if not remark and i.source.startswith("plugin:") and plugin_calls[i.source]:
                remark = "other parts of its plugin are called"
            quiet.append({"item": i.label, "kind": i.kind, "last": str(use[k].last) if use[k].last else None, "remark": remark})
            second = [f"the bare name reaches {names[id(beaten[k])]}"] if k in beaten else []
            second += [missing] if missing else []
            # one part of a plugin cannot be switched off alone
            if covered and second and not remark and not i.hidden and action[k] == "keep" and not i.source.startswith("plugin:"):
                action[k] = "switch off"
                reasons[k].append(f"not called in {days} days, and {' and '.join(second)}; to do it, {_off(i, k in beaten)}{', or repair it' if missing else ''}")
        if missing and action[k] != "switch off":
            reasons[k].append("repair: " + missing)

    cut, vague = [], []
    for i in listed:
        k, n = id(i), len(i.text)
        got = _shown(i, listing)
        why = ""
        if n > cap and not i.name_only:
            why = f"{n} characters, and the listing stops at {cap}"
        elif got and got[0] < got[1] and not i.name_only:
            why = f"the last recorded listing showed {got[0]} of {got[1]} characters"
        if why:
            cut.append({"item": i.label, "why": why, "over_cap": n > cap})
        if n > cap and action[k] == "keep" and _editable(i):
            action[k] = "rewrite"
            reasons[k].append(f"description has {why}")
    for i in items:
        if i.kind != "mcp" and not i.hidden and not i.when and not WHEN.search(i.description):
            vague.append(i.label)
    for c in over:
        if c.refers or "merge" in (action[id(c.a)], action[id(c.b)]) or "switch off" in (action[id(c.a)], action[id(c.b)]):
            continue
        able = [i for i in sorted((c.a, c.b), key=rank) if _editable(i)]
        if not able:  # the text of a plugin or synced skill is replaced at the next update
            continue
        weak = able[-1]
        strong = c.a if weak is c.b else c.b
        if action[id(weak)] == "keep":
            action[id(weak)] = "rewrite"
        reasons[id(weak)].append(f"claims the same requests as {names[id(strong)]}: {', '.join(c.shared[:4])}")
    for i in items:  # a missing "when" alone is a fact in its own table, not a proposal
        if i.label in vague and (action[id(i)] == "rewrite" or (action[id(i)] == "keep" and not i.description and _editable(i))):
            action[id(i)] = "rewrite"
            reasons[id(i)].append("the description does not say when to use it" if i.description else "it has no description")

    order = ["merge", "switch off", "rewrite", "keep"]
    kinds: dict[str, dict[str, int]] = {}
    for i in items:
        src = i.source.split(":")[0]
        kinds.setdefault(i.kind, {}).setdefault(src, 0)
        kinds[i.kind][src] += 1
    total = sum(size.values())
    out: dict = {
        "installed": kinds,
        "total": len(items),
        "in_switched_off_plugins": stock.off,
        "notes": stock.notes,
        "listing": {
            "entries": len(listed),
            "estimated_tokens": total,
            "budget_tokens": round(context * share),
            "context_tokens": context,
            "cap_characters": cap,
            "source": RULES,
            "largest": [{"item": i.label, "estimated_tokens": size[id(i)]} for i in sorted(listed, key=lambda i: (-size[id(i)], i.label))[:5]],
            "recorded": listing.at if listing else None,
        },
        "copies": [{"a": c.a.label, "b": c.b.label, "same": c.same, "likeness": round(c.likeness, 3), "differs": c.differs} for c in same],
        "same_requests": [
            {
                "a": c.a.label,
                "b": c.b.label,
                "share": round(c.share, 2),
                "quoted": [q.strip('"') for q in c.quoted],
                "shared": c.shared,
                "one_names_the_other": c.refers,
            }
            for c in over
        ],
        "cut": cut,
        "no_when": vague,
        "clashes": [{"name": c.name, "items": [i.label for i in c.items], "wins": c.wins.label if c.wins else None, "why": c.why} for c in clash],
        "broken": [{"item": i.label, "missing": i.broken} for i in items if i.broken],
        "proposals": sorted(
            ({"item": i.label, "kind": i.kind, "do": action[id(i)], "why": "; ".join(reasons[id(i)])} for i in items if reasons[id(i)]), key=lambda p: (order.index(p["do"]), p["item"])
        ),
        "keep_without_remark": sum(1 for i in items if not reasons[id(i)]),
    }
    if history:
        rows = []
        for i in items:
            u = use[id(i)]
            rows.append({"item": i.label, "kind": i.kind, "calls": recent[id(i)], "typed": u.typed, "named": u.named, "self": u.self, "last": str(u.last) if u.last else None})
        out["use"] = {
            "days": days,
            "since": str(since),
            "sessions": history.files,
            "unreadable": history.unreadable,
            "records_from": str(history.first) if history.first else None,
            "covers_window": covered,
            "called": sum(1 for r in rows if r["calls"]),
            "rows": sorted(rows, key=lambda r: (-r["calls"], r["item"])),
            "seasonal": seasonal,
            "not_called": sorted(quiet, key=lambda q: (q["last"] or "", q["item"])),
            "not_installed_here": dict(sorted(unknown.items(), key=lambda x: (-x[1], x[0]))),
        }
    return out


def _cell(x: object) -> str:
    text = " ".join("".join(c if c.isprintable() else " " for c in str(x)).split())
    return text.replace("|", "\\|")


def table(head: list[str], rows: list[list[object]]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(_cell(x) for x in r) + " |" for r in rows]


def markdown(d: dict, top: int = 20) -> str:
    """The report a person reads. top limits each table, 0 shows all."""
    out = ["# What is installed", ""]

    def show(title: str, head: list[str], rows: list[list[object]], note: str = "") -> None:
        if not rows:
            return
        out.extend(["", f"## {title} ({len(rows)})", ""] + ([note, ""] if note else []))
        out.extend(table(head, rows[: top or None]))
        if top and len(rows) > top:
            out.extend(["", f"{len(rows) - top} more, shown with --all."])

    places = [p for p in ("user", "project", "local", "synced", "plugin") if any(p in v for v in d["installed"].values())]
    out += table(["kind", *places, "all"], [[k, *(v.get(p, 0) for p in places), sum(v.values())] for k, v in d["installed"].items()]) if d["total"] else ["Nothing was found."]
    if d["in_switched_off_plugins"]:
        out += ["", f"{d['in_switched_off_plugins']} more are in plugins that are switched off. They are left out below."]
    s = d["listing"]
    fit = "over" if s["estimated_tokens"] > s["budget_tokens"] else "within"
    out += [
        "",
        f"Listing of skills and commands: {s['entries']} entries, about {s['estimated_tokens']:,} tokens if nothing were cut. That is {fit} the budget "
        f"of {s['budget_tokens']:,} (share of a context of {s['context_tokens']:,}). Over the budget, Claude Code drops descriptions, "
        f"starting with the skills called least. One description stops at {s['cap_characters']:,} characters.",
        f"Rules: {s['source']}. Token counts are estimates. Skills that Claude Code itself brings are not counted.",
    ]
    for n in d["notes"]:
        out += ["", f"Note: {_cell(n)}"]

    if "use" in d:
        u = d["use"]
        out += ["", f"## Calls since {u['since']}", ""]
        if not u["records_from"]:
            out += ["No transcripts were found, so nothing can be said about use."]
        else:
            out += [f"{u['sessions']} session files, records from {u['records_from']}. {u['called']} of {d['total']} were called."]
            if u["not_installed_here"]:
                n = sum(u["not_installed_here"].values())
                out += [f"{n:,} more calls went to {len(u['not_installed_here'])} names outside this inventory: built in, claude.ai connectors, or removed since."]
            if not u["covers_window"]:
                out += [f"The records do not reach back {u['days']} days, so nothing is proposed for switching off."]
            out += ["Not called does not mean useless: a skill for a yearly report is quiet for eleven months. Old transcripts may also have been deleted.", ""]
            rows = [[r["item"], r["kind"], r["calls"], r["typed"], r["named"], r["self"], r["last"] or "never"] for r in u["rows"] if r["calls"]]
            out += table(["item", "kind", "calls", "typed /name", "named in the message", "chosen by the agent", "last"], rows[: top or None]) if rows else ["None was called."]
            if top and len(rows) > top:
                out += ["", f"{len(rows) - top} more, shown with --all."]
        rows = [[x["item"], x["last"], x["longest_gap_days"]] for x in u["seasonal"]]
        show("Comes and goes", ["item", "last call", "longest gap in days"], rows, "Not called lately, but earlier use also had long gaps. Keep these unless you know better.")

        rows = [[x["item"], x["last"] or "no call on record", x["remark"]] for x in u["not_called"]]
        show("Not called", ["item", "last call", "remark"], rows, f"In the last {u['days']} days, as far as the records go. This is a fact, not advice to switch them off.")

    rows = [[c["a"], c["b"], "same" if c["same"] else f"{math.floor(c['likeness'] * 100)}%", "; ".join(x[:90] + " ..." * (len(x) > 90) for x in c["differs"][:3]) or "none"] for c in d["copies"]]
    show("Copies", ["one", "other", "likeness", "difference"], rows)
    purpose = {True: " (one names the other, so this may be on purpose)", False: ""}
    show(
        "Descriptions that claim the same requests",
        ["one", "other", "overlap", "shared words"],
        [[c["a"], c["b"], f"{round(c['share'] * 100)}%", ", ".join(c["shared"][:6]) + purpose[c["one_names_the_other"]]] for c in d["same_requests"]],
        "Overlap is the weighted share of the smaller description. It compares words, not meaning.",
    )
    note = f"Recorded listing: {s['recorded']}." if s["recorded"] else "No recorded listing was found, so only the length rule was checked."
    show("Cut in the listing", ["item", "why"], [[c["item"], c["why"]] for c in d["cut"]], note)
    show("No word on when to use it", ["item"], [[x] for x in d["no_when"]])
    show("Names that clash", ["name", "installed as", "bare name reaches", "why"], [[c["name"], ", ".join(c["items"]), c["wins"] or "unclear", c["why"]] for c in d["clashes"]])
    show("Files that are missing", ["item", "missing"], [[b["item"], ", ".join(b["missing"][:5])] for b in d["broken"]])
    show("Proposals", ["do", "item", "why"], [[p["do"], p["item"], p["why"]] for p in d["proposals"]], "Text only. gyeopchim removes and changes nothing.")
    out += ["", f"{d['keep_without_remark']} of {d['total']} have no remark."]
    return "\n".join(out) + "\n"
